"""经营驾驶舱避免同一请求重复计算异常。"""
from __future__ import annotations

from app.services import decision_center


def test_overview_detects_anomalies_once(api, monkeypatch):
    real = decision_center.detect_anomalies
    calls = []

    def counted(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(decision_center, "detect_anomalies", counted)
    db = api.session()
    try:
        decision_center.overview(db, "30d")
    finally:
        db.close()

    assert len(calls) == 1
