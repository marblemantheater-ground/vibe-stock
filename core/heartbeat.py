"""Uptime Kuma Push 모니터: 매매 프로그램이 살아 있는지 일정 간격으로 알린다.

.env 에 UPTIME_KUMA_PUSH_URL (Kuma 에서 Push 모니터를 만들 때 받은 주소) 을 넣으면 켜지고, 없으면 아무 일도 하지 않는다.
  - 간격: UPTIME_KUMA_INTERVAL_SEC (기본 60초). Kuma 모니터의 Heartbeat Interval 을 이보다 넉넉하게 (예: 120초)
  - up   : 정상 (휴장 대기·매매 중·일시정지·하루 목표 달성 등). 메시지에 지금 상태
  - down : 긴급 정지·하루 손실 한도·최대 낙폭 한도·시장 급락, 매매 중 웹소켓이 몇 분 넘게 끊김, 프로그램 종료
  - 아무것도 오지 않음: 프로그램이 꺼졌거나 멈춤 (이벤트 루프가 막힘) → Kuma 가 down 처리
ping 칸에는 이벤트 루프 지연(ms)을 보낸다 (매매 루프가 밀리는지 Kuma 그래프로 볼 수 있음).
주소에는 토큰이 들어 있으므로 로그에 남기지 않는다. 전송이 실패해도 매매에는 영향이 없다.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import TYPE_CHECKING

import httpx

if TYPE_CHECKING:
    from risk.guard import RiskStore

log = logging.getLogger(__name__)

_DOWN_HALTS = {"KILL", "DAILY_LOSS", "MAX_DRAWDOWN", "MARKET_DROP"}   # 사람이 봐야 하는 중지. 일시정지·목표 달성·연속 손절은 정상
_WS_DOWN_SEC = 180.0         # 매매 중 웹소켓이 이 시간 넘게 끊겨 있으면 down
_FAIL_LOG_EVERY_SEC = 1800.0  # 전송 실패 경고는 30분에 한 번
_MAX_MSG = 250


class HeartbeatState:
    """main 이 지금 하는 일을 적어 두는 곳 (Push 를 끈 경우에도 써도 된다)."""

    def __init__(self) -> None:
        self.phase = "시작 중"
        self.ws = None                       # 매매 중인 KisWebSocket (connected: asyncio.Event)
        self._ws_down_since: float | None = None

    def set(self, phase: str, ws=None) -> None:
        self.phase, self.ws = phase, ws
        self._ws_down_since = None

    def status(self, risk_store: RiskStore | None) -> tuple[bool, str]:
        msg = self.phase
        halt = (risk_store.load().get("halt") if risk_store else None) or {}
        if halt:
            from risk.guard import HaltKind
            try:
                label = HaltKind(halt.get("kind")).label
            except ValueError:
                label = str(halt.get("kind"))
            reason = halt.get("reason") or ""
            if halt.get("kind") in _DOWN_HALTS:
                return False, f"{label}: {reason}" if reason else label
            msg += f" · {label}"
        ws = self.ws
        if ws is not None:
            if ws.connected.is_set():
                self._ws_down_since = None
            else:
                now = time.monotonic()
                self._ws_down_since = self._ws_down_since or now
                down = now - self._ws_down_since
                if down >= _WS_DOWN_SEC:
                    return False, f"{self.phase} · 웹소켓 끊김 {down / 60:.0f}분 (재접속 시도 중)"
                msg += " · 웹소켓 재접속 중"
        return True, msg


beat = HeartbeatState()


class KumaPusher:
    def __init__(self, url: str, interval_sec: float, risk_store: RiskStore | None, prefix: str = ""):
        self._url = url.split("?", 1)[0]     # Kuma 가 보여 주는 예시 주소의 ?status=up&msg=OK&ping= 는 떼고 직접 붙인다
        self._interval = max(10.0, interval_sec)
        self._risk = risk_store
        self._prefix = prefix
        self._task: asyncio.Task | None = None
        self._http: httpx.AsyncClient | None = None
        self._failing_since: float | None = None
        self._last_fail_log = 0.0

    @classmethod
    def from_env(cls, risk_store: RiskStore | None, prefix: str = "") -> KumaPusher | None:
        url = os.getenv("UPTIME_KUMA_PUSH_URL", "").strip()
        if not url:
            return None
        if not url.startswith(("http://", "https://")):
            log.warning("UPTIME_KUMA_PUSH_URL 형식 오류 (http:// 또는 https:// 로 시작해야 함) → Push 모니터 끔")
            return None
        try:
            interval = float(os.getenv("UPTIME_KUMA_INTERVAL_SEC") or 60)
        except ValueError:
            interval = 60.0
        return cls(url, interval, risk_store, prefix)

    def start(self) -> None:
        self._http = httpx.AsyncClient(timeout=10)
        self._task = asyncio.create_task(self._run(), name="uptime-kuma")
        log.info("Uptime Kuma Push 모니터 켬 (%.0f초 간격)", self._interval)

    async def stop(self, message: str = "프로그램 종료") -> None:
        """루프를 멈추고 마지막으로 down 을 보낸다 (Kuma 가 기다리지 않고 바로 알림)."""
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        if self._http:
            await self._send(False, message, 0)
            await self._http.aclose()
            self._http = None

    async def _run(self) -> None:
        lag_ms = 0
        while True:
            try:
                up, msg = beat.status(self._risk)
            except Exception as e:   # 상태 확인이 실패해도 살아 있다는 신호는 보낸다
                up, msg = True, f"{beat.phase} (상태 확인 오류: {type(e).__name__})"
            await self._send(up, msg, lag_ms)
            t0 = time.monotonic()
            await asyncio.sleep(self._interval)
            lag_ms = max(0, round((time.monotonic() - t0 - self._interval) * 1000))

    async def _send(self, up: bool, msg: str, ping_ms: int) -> None:
        params = {"status": "up" if up else "down", "msg": (self._prefix + msg)[:_MAX_MSG], "ping": str(ping_ms)}
        try:
            resp = await self._http.get(self._url, params=params)
            ok = resp.status_code == 200 and (resp.json() or {}).get("ok", True) is not False
            err = "" if ok else f"HTTP {resp.status_code} {resp.text[:100]}"
        except (httpx.HTTPError, ValueError) as e:
            ok, err = False, f"{type(e).__name__}: {e}"
        now = time.monotonic()
        if ok:
            if self._failing_since is not None:
                log.info("Uptime Kuma 전송 복구 (%.0f분 동안 실패)", (now - self._failing_since) / 60)
            self._failing_since = None
            return
        self._failing_since = self._failing_since or now
        if now - self._last_fail_log >= _FAIL_LOG_EVERY_SEC:
            self._last_fail_log = now
            # 주소(토큰 포함)는 남기지 않는다. 경고 수준이라 슬랙으로도 가지 않는다
            log.warning("Uptime Kuma 전송 실패 (매매는 계속): %s", err.replace(self._url, "<push url>"))
