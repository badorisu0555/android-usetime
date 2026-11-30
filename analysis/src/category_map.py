# ==== アプリ → カテゴリの対応表（公開用の最小版）====
# 判定の単位はパッケージ名。SNS と ゲーム だけが「娯楽」。
# 本人の実データでは、手元の全アプリ（約250個）に分類した表を src/category_map_private.py に置く
# （そのファイルは .gitignore で公開されない。step2 は、あればそちらを優先して使う）
SNS = """com.google.android.youtube com.instagram.android com.twitter.android jp.unext.mediaplayer
com.amazon.avod.thirdpartyclient""".split()
GAME = """com.supercell.clashroyale com.scatterlab.messenger""".split()
STUDY = """com.anthropic.claude com.amazon.kindle""".split()
LIFE = """jp.naver.line.android com.google.android.apps.maps""".split()
OTHER = """com.android.chrome com.sec.android.app.launcher""".split()
# 用途不明のまま仮分類したアプリ（公開版は無し）
UNSURE = []

CATEGORY = {}
for cat, lst in [('SNS', SNS), ('ゲーム', GAME), ('学習', STUDY), ('日常生活', LIFE), ('その他', OTHER)]:
    for p in lst:
        assert p not in CATEGORY, ('重複', p)   # 同じアプリが2つのカテゴリに入っていないか確認
        CATEGORY[p] = cat
