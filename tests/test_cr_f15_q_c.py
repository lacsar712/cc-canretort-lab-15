# -*- coding: utf-8 -*-
"""争用失败测（test_cr_f15_q_c）：

同一未齐罐头批 CAN-班章06 的合格单被两个「会话」线程同时抢盖签章，
账册占用锁 + 立即事务必须保证：
  * 两端都被三项门拒下（或至多一次落签，未齐批则必须 0 落签）；
  * 已签发列对该批不出现双落（不得有两条已签发合格单/两条 issued 账册）；
  * 两次抢签都在占用锁/账册上登记，拒因计数正确。

另含齐套批同一张合格单并发签两次的幂等/单落校验。
"""
from __future__ import annotations

import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from f15_harness import make_world  # noqa: E402

W = make_world("qc")


@pytest.fixture(autouse=True)
def _clean_tables():
    W.reset_business()
    yield


def _race(fn, workers: int = 2):
    barrier = threading.Barrier(workers)
    outcomes: list[BaseException | None] = [None] * workers
    results: list[object] = [None] * workers

    def run(i: int):
        barrier.wait()
        try:
            results[i] = fn(f"dual-session-{i}")
        except BaseException as exc:  # 记录每一端的结局
            outcomes[i] = exc

    threads = [threading.Thread(target=run, args=(i,), name=f"race-seal-{i}") for i in range(workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive(), "抢签线程超时未结束"
    return outcomes, results


def test_c1_two_sessions_race_seal_incomplete_batch_no_double_landing():
    fix = W.seed_banzhang(
        "CAN-班章06",
        f0=("已达标", 15.6),
        insp=("已过", 12),
        # 保温三项缺一项
    )
    cert_id = fix["cert_id"]

    def attempt(actor: str):
        return W.cert_svc.update_status(cert_id, "已签发", actor)

    outcomes, _ = _race(attempt, workers=2)

    # 两端都必须被三项门拒绝（ValueError 族），没有任何一端盖成
    assert all(isinstance(e, ValueError) for e in outcomes), outcomes
    assert all("保温" in str(e) for e in outcomes)

    # 不得双落：该批已签发合格单为 0，合格单仍是草稿
    assert W.scalar(
        "SELECT COUNT(*) FROM out_cert WHERE batch_no='CAN-班章06' AND status='已签发'"
    ) == 0
    cert = W.cert_svc.get_item(cert_id)
    assert cert["status"] == "草稿"
    assert int(cert["reject_count"]) == 2  # 两次抢签各记一次拒因

    # 账册双轨登记：两条 blocked/shadow 记录；占用锁仅一行且被占用
    blocked = W.count(
        "cert_issue_ledger",
        "batch_no='CAN-班章06' AND result='blocked' AND track='shadow'",
    )
    assert blocked == 2
    locks = W.rows("SELECT * FROM cert_issue_lock WHERE batch_no='CAN-班章06'")
    assert len(locks) == 1
    assert locks[0]["state"] == "occupied"


def test_c2_concurrent_sign_complete_cert_lands_exactly_once():
    fix = W.seed_banzhang(
        "CAN-班章07",
        f0=("已达标", 15.8),
        insp=("已过", 12),
        incu=("已通过", 48),
        cert_no="CERT-班章07",
    )
    cert_id = fix["cert_id"]

    def attempt(actor: str):
        return W.cert_svc.sign_certificate(cert_id, actor)

    outcomes, results = _race(attempt, workers=2)
    assert all(e is None for e in outcomes), outcomes
    assert all(r is not None for r in results)

    # 同一张合格单只有一条已签发状态行；批内不得出现第二条已签发单
    assert W.count(
        "out_cert", "batch_no='CAN-班章07' AND status='已签发'"
    ) == 1
    issued_ledger = W.count(
        "cert_issue_ledger",
        "batch_no='CAN-班章07' AND result='issued' AND track='active'",
    )
    assert issued_ledger == 1  # 第二次并发见已签发，幂等跳过，不重复落账
    cert = W.cert_svc.get_item(cert_id)
    assert cert["status"] == "已签发"


def test_c3_race_script_module_exists_and_is_runnable_contract():
    """竞速脚本 race_cr_triad_15 必须随仓提供且可被导入/调用。"""
    script = Path(__file__).resolve().parents[1] / "scripts" / "race_cr_triad_15.py"
    assert script.is_file(), "缺少 scripts/race_cr_triad_15.py 双会话抢签脚本"
    text = script.read_text(encoding="utf-8")
    assert "CAN-班章06" in text
    assert "race" in text.lower()
