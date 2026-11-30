#!/bin/bash
# ステップ1〜9を順に実行し、画面に出る内容を output/ に保存する
#   ダミーデータで試す：  python3 src/make_dummy_data.py && bash run_all.sh
#   実データで動かす：    AW_DATA_DIR=data/raw bash run_all.sh   （data/raw に書き出しJSONを置く）
set -e
cd "$(dirname "$0")"
mkdir -p output
for f in step1_prep step2_classify step3_trend step4_hypotheses step5_h4 step6_app_bias \
         step7_zeta_threshold step456_hypotheses_all step8_zencho_eval step9_zencho_decision; do
    echo "== $f"
    python3 src/$f.py > output/${f}_output.txt
done
echo "完了：output/ に結果を保存しました"
