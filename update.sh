#!/usr/bin/env bash
# vibe-stock 업데이트 (macOS): 장 시간 확인 → 매매 프로그램 정리 후 종료 → git pull → 패키지·설정 확인 → 다시 시작
# 사용법: ./update.sh  (장 마감 정산 10:00 이후 ~ 프리마켓 18:00 전 권장)
set -u
cd "$(dirname "$0")"
PY=.venv/bin/python

echo "=== [1/5] 장 시간 확인 ==="
if [ -x "$PY" ]; then
    if ! "$PY" -c "import sys; from market.clock import MarketClock, Session; s = MarketClock().session(); print('현재 시장:', s.label); sys.exit(1 if s is not Session.CLOSED else 0)"; then
        echo "지금은 장 시간입니다. 업데이트하는 동안 1~2분 매매가 멈춥니다."
        read -r -p "그래도 지금 업데이트할까요? [y/N] " yn
        case "$yn" in [yY]*) ;; *) echo "업데이트를 취소했습니다."; exit 1;; esac
    fi
fi

echo; echo "=== [2/5] 매매 프로그램 정리 후 종료 ==="
if [ -x "$PY" ] && ! "$PY" main.py --shutdown; then
    echo "[오류] 매매 프로그램이 시간 안에 종료되지 않았습니다. 업데이트하지 않았습니다."; exit 1
fi

echo; echo "=== [3/5] git pull ==="
if ! git pull; then
    echo "[오류] git pull 실패. 코드는 바뀌지 않았습니다 → 기존 버전으로 다시 시작합니다."
    nohup ./run.sh >> logs/console.out 2>&1 &
    exit 1
fi

echo; echo "=== [4/5] 패키지 설치 · 코드 · 설정 확인 ==="
if [ -x "$PY" ]; then
    if ! { "$PY" -m pip install -q --disable-pip-version-check -r requirements.txt \
           && "$PY" -m compileall -q main.py backtest broker config core market report risk sim strategy web >/dev/null \
           && "$PY" main.py --risk-status; }; then
        echo "[오류] 새 버전 확인 실패. 매매 프로그램을 시작하지 않았습니다."
        echo "       이전 버전으로 되돌리려면: git reset --hard ORIG_HEAD 후 ./run.sh"
        exit 1
    fi
fi

echo; echo "=== [5/5] 매매 프로그램 시작 (백그라운드, 출력은 logs/console.out) ==="
mkdir -p logs
nohup ./run.sh >> logs/console.out 2>&1 &
echo "완료! 진행 상황: tail -f logs/trader.log"
