from datetime import datetime, timedelta, timezone

from worker.jobhub.ops import keepalive, metrics


def rows(cpu, n=1000, mem=10, net=0.1):
    return [{"cpu": cpu, "mem": mem, "net_mbps": net} for _ in range(n)]


def test_percentile():
    assert metrics.percentile([1, 2, 3, 4, 100], 95) > 50
    assert metrics.percentile([], 95) == 0


def test_idle_scraper_is_flagged():
    assert metrics.report(rows(1.5))["idle_risk"] is True


def test_p95_needs_more_than_5_percent_of_time_busy():
    busy = rows(100, 40) + rows(1, 960)      # 4% busy -> p95 still low
    assert metrics.report(busy)["idle_risk"] is True
    busy = rows(100, 80) + rows(1, 920)      # 8% busy -> p95 high
    assert metrics.report(busy)["idle_risk"] is False


def test_any_metric_clearing_threshold_is_enough():
    assert metrics.report(rows(1, mem=60))["idle_risk"] is False


def test_keepalive_skips_when_safe_and_runs_without_data():
    assert keepalive.needed(rows(80)) is False
    assert keepalive.needed(rows(1)) is True
    assert keepalive.needed([]) is True


def test_csv_roundtrip_and_window(tmp_path):
    p = tmp_path / "m.csv"
    old = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat(timespec="seconds")
    new = datetime.now(timezone.utc).isoformat(timespec="seconds")
    metrics.append({"ts": old, "cpu": 5, "mem": 5, "net_mbps": 0}, p)
    metrics.append({"ts": new, "cpu": 7, "mem": 5, "net_mbps": 0}, p)
    got = metrics.read(p, days=7)
    assert [r["cpu"] for r in got] == [7.0]
    metrics.prune(p, days=7)
    assert len(metrics.read(p, days=30)) == 1
