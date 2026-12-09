# -*- coding: utf-8 -*-
"""跨步锁测试：坏魔数禁止跨过帧/解压中游直接开校验。

覆盖：
- 失败测甲：校验行已落而魔数仍坏（写口必须拒，主计数不得涨）；
- 失败测乙：报告策略把跨步核验对账成可出报假绿（必须拒）；
- 争用失败测：同样本双席抢跨步校验（同键只许一单）；
- 半包流式重放：拒因码跨切法稳定复现；
- 账实对账：三册一致，坏头影子摘要不得当正式。
"""
from __future__ import annotations

import json
import os
import struct
import sys
import threading
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

_MODULE_PREFIXES = ("db", "auth", "seed", "session_util", "http_core", "services")


def _load_fresh_app(data_dir: Path):
    """整组后端模块从 sys.modules 摘除后重导入，得到绑定同一新 DB_PATH 的模块图。"""
    for name in list(sys.modules):
        if name == "services" or name.startswith(_MODULE_PREFIXES):
            sys.modules.pop(name, None)
    os.environ["MALFRAME_DATA"] = str(data_dir)
    os.environ["LAB_FRONTEND"] = str(Path(__file__).resolve().parents[1] / "frontend")
    import http_core  # noqa: E402

    http_core.boot()
    return http_core


GOOD_FRAME = b"MF01" + struct.pack(">I", len(b"hello-malframe-probe")) + b"hello-malframe-probe"
BAD_HEAD = b"XX99" + b"\x00" * 20


@pytest.fixture()
def lab(tmp_path):
    http_core = _load_fresh_app(tmp_path / "mfdata")

    def call(method: str, path: str, body=None, cookies=None):
        st, b, *_ = http_core.handle(method, path, body or {}, cookies or {}, {})
        return st, json.loads(b.decode())

    _, login = call("POST", "/api/login", {"username": "admin", "password": "admin123"})
    ck = {"malframe_session": login["token"]}
    return {"call": call, "cookies": ck}


def test_streaming_replay_reason_stable(lab):
    """半包流式重放：坏头在所有切法下拒因码一致且稳定。"""
    call, ck = lab["call"], lab["cookies"]
    st, rep = call("POST", "/api/gate/replay", {"hex": BAD_HEAD.hex()}, ck)
    assert st == 200
    assert rep["status"] == "失败"
    assert rep["stable"] is True
    assert rep["code"] == "MAG_GUARD_BAD_HEAD"
    assert set(rep["reason_codes"]) == {"MAG_GUARD_BAD_HEAD"}
    assert len(rep["runs"]) == 3
    assert all(r["result"]["status"] == "失败" for r in rep["runs"])
    assert all(r["result"]["code"] == "MAG_GUARD_BAD_HEAD" for r in rep["runs"])
    _, empty = call("POST", "/api/gate/replay", {"hex": ""}, ck)
    assert empty["stable"] is True and empty["code"] == "MAG_GUARD_BAD_HEAD"
    _, good = call("POST", "/api/gate/replay", {"hex": GOOD_FRAME.hex()}, ck)
    assert good["status"] == "成功" and good["stable"] is True


def test_guarded_checksum_blocks_bad_head(lab):
    """坏头经守卫校验口不得落摘要；好头正常出摘要。"""
    call, ck = lab["call"], lab["cookies"]
    st, res = call("POST", "/api/codec/checksum", {"hex": BAD_HEAD.hex()}, ck)
    assert res["status"] == "失败"
    assert res["code"] == "MAG_GUARD_BAD_HEAD"
    assert res.get("guarded") is True
    st, ok = call("POST", "/api/codec/checksum", {"hex": GOOD_FRAME.hex()}, ck)
    assert ok["status"] == "成功" and ok["algo"] == "sha256"
    assert ok.get("guarded") is False


def test_failure_a_checksum_row_while_magic_bad(lab):
    """失败测甲：坏魔数展档 ARC-BAD 下核验写入被拒，主计数不涨。"""
    call, ck = lab["call"], lab["cookies"]
    _, before = call("GET", "/api/checksums/summary", None, ck)
    st, rej = call(
        "POST", "/api/checksums",
        {"chk_no": "CHK-SHADOW", "arc_no": "ARC-BAD", "algo": "sha256",
         "expect_hex": "ab" * 32, "got_hex": "cd" * 32, "status": "正式"},
        ck,
    )
    assert st == 409 and rej["code"] == "MAG_GUARD_BAD_HEAD"
    _, after = call("GET", "/api/checksums/summary", None, ck)
    assert after["total"] == before["total"]
    st, broken = call(
        "POST", "/api/checksums",
        {"chk_no": "CHK-GHOST", "arc_no": "ARC-GHOST", "algo": "sha256",
         "expect_hex": "ab" * 32, "got_hex": "cd" * 32, "status": "正式"},
        ck,
    )
    assert st == 409 and broken["code"] == "MAG_GUARD_BROKEN_CHAIN"
    st, ok = call(
        "POST", "/api/checksums",
        {"chk_no": "CHK-OK1", "arc_no": "ARC-01", "algo": "sha256",
         "expect_hex": "ab" * 32, "got_hex": "cd" * 32, "status": "待验"},
        ck,
    )
    assert st == 200 and ok["item"]["chk_no"] == "CHK-OK1"


def test_failure_b_report_false_green(lab):
    """失败测乙：报告策略不得把跨步/无据核验对账成可出报假绿。"""
    call, ck = lab["call"], lab["cookies"]
    st, rej = call(
        "POST", "/api/reports",
        {"rpt_no": "RPT-FAKE", "chk_no": "CHK-NOPE", "score": 99, "verdict": "可出报", "status": "正式"},
        ck,
    )
    assert st == 409 and rej["code"] == "MAG_GUARD_BROKEN_CHAIN"
    from db import connect, now_iso

    ts = now_iso()
    with connect() as conn:
        conn.execute(
            "INSERT INTO checksum_verify(chk_no, arc_no, algo, expect_hex, got_hex, status, note, actor, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            ["CHK-SHADOW", "ARC-BAD", "sha256", "ab" * 32, "cd" * 32, "正式", "shadow", "tester", ts, ts],
        )
        conn.commit()
    st, rej = call(
        "POST", "/api/reports",
        {"rpt_no": "RPT-SHADOW", "chk_no": "CHK-SHADOW", "score": 99, "verdict": "可出报", "status": "正式"},
        ck,
    )
    assert st == 409 and rej["code"] == "MAG_GUARD_BAD_HEAD"
    # 再模拟一条已落库的假绿报告（引用坏头影子核验），对账必须亮红。
    with connect() as conn:
        conn.execute(
            "INSERT INTO fight_report(rpt_no, chk_no, score, verdict, status, note, actor, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            ["RPT-DIRTY", "CHK-SHADOW", 99.0, "可出报", "正式", "false-green", "tester", ts, ts],
        )
        conn.commit()
    st, guard = call("GET", "/api/gate/guard", None, ck)
    rec = guard["reconcile"]
    assert rec["pages"]["checksums"]["red"] is True
    assert rec["ledgers"]["checksums"]["shadow"] >= 1
    assert rec["pages"]["reports"]["red"] is True
    assert rec["ledgers"]["reports"]["false_green"] >= 1
    assert rec["consistent"] is False


def test_contention_two_seats_same_key(lab):
    """争用失败测：双席并发抢同一核验键只许一单；抢坏头跨步核双双被挡。"""
    call, ck = lab["call"], lab["cookies"]
    results: list[tuple[int, str]] = []
    barrier = threading.Barrier(2)

    def seat(seat_no: int):
        barrier.wait()
        st, body = call(
            "POST", "/api/checksums",
            {"chk_no": "CHK-RACE", "arc_no": "ARC-01", "algo": "sha256",
             "expect_hex": "ab" * 32, "got_hex": "cd" * 32, "status": "待验"},
            dict(ck),
        )
        results.append((st, body.get("code") or body.get("item", {}).get("chk_no", "")))

    t1 = threading.Thread(target=seat, args=(1,))
    t2 = threading.Thread(target=seat, args=(2,))
    t1.start(); t2.start(); t1.join(); t2.join()
    oks = [r for r in results if r[0] == 200]
    rejects = [r for r in results if r[0] == 409]
    assert len(oks) == 1 and len(rejects) == 1
    assert rejects[0][1] == "MAG_GUARD_DUP_KEY"

    bad_results: list[tuple[int, str]] = []
    barrier2 = threading.Barrier(2)

    def bad_seat(seat_no: int):
        barrier2.wait()
        st, body = call(
            "POST", "/api/checksums",
            {"chk_no": f"CHK-BADRACE-{seat_no}", "arc_no": "ARC-BAD", "algo": "sha256",
             "expect_hex": "ab" * 32, "got_hex": "cd" * 32, "status": "正式"},
            dict(ck),
        )
        bad_results.append((st, body.get("code", "")))

    t3 = threading.Thread(target=bad_seat, args=(1,))
    t4 = threading.Thread(target=bad_seat, args=(2,))
    t3.start(); t4.start(); t3.join(); t4.join()
    assert len(bad_results) == 2
    assert all(st == 409 and code == "MAG_GUARD_BAD_HEAD" for st, code in bad_results)


def test_sample_promote_locked_and_reconcile(lab):
    """入库工作台：坏头样本禁翻现行灯；三册账实对账收口、徽标互斥。"""
    call, ck = lab["call"], lab["cookies"]
    st, rej = call("POST", "/api/samples/2/status", {"status": "正式"}, ck)
    assert st == 409 and rej["code"] == "MAG_GUARD_BAD_HEAD"
    st, ok = call("POST", "/api/samples/2/status", {"status": "截断"}, ck)
    assert st == 200 and ok["item"]["status"] == "截断"
    st, guard = call("GET", "/api/gate/guard", None, ck)
    rec = guard["reconcile"]
    assert rec["pages"]["samples"]["red"] is True
    assert rec["pages"]["checksums"]["red"] is False
    assert rec["pages"]["reports"]["red"] is False
    badges = guard["guard"]["samples"]
    assert badges["SMP-BADMAG"]["badge"] == "坏头"
    assert badges["SMP-DRAFT"]["badge"] == "可核"
    st, triage = call("GET", "/api/gate/triage", None, ck)
    locks = [i for i in triage["items"] if i["kind"] == "跨步锁"]
    assert any(i["code"] == "MAG_GUARD_BAD_HEAD" and i["ref"] == "入库工作台" for i in locks)


def test_chain_after_midstream_green_allows_report(lab):
    """走完中游后核验→报告现行结局可推进，同一键禁止双开。"""
    call, ck = lab["call"], lab["cookies"]
    st, _ = call(
        "POST", "/api/checksums",
        {"chk_no": "CHK-G", "arc_no": "ARC-01", "algo": "sha256",
         "expect_hex": "ab" * 32, "got_hex": "cd" * 32, "status": "待验"},
        ck,
    )
    assert st == 200
    st, _ = call(
        "POST", "/api/reports",
        {"rpt_no": "RPT-G", "chk_no": "CHK-G", "score": 90, "verdict": "通过", "status": "正式"},
        ck,
    )
    assert st == 200
    st, dup = call(
        "POST", "/api/reports",
        {"rpt_no": "RPT-G", "chk_no": "CHK-G", "score": 90, "verdict": "通过", "status": "正式"},
        ck,
    )
    assert st == 409 and dup["code"] == "MAG_GUARD_DUP_KEY"
    st, guard = call("GET", "/api/gate/guard", None, ck)
    assert guard["guard"]["reports"]["RPT-G"]["badge"] == "可核"


def test_release_guard_chain(lab):
    """放行签发：报告链干净才放行，坏据被拒。"""
    call, ck = lab["call"], lab["cookies"]
    # RPT-01（种子）→ CHK-01 → ARC-01 走通，可签新单。
    st, ok = call(
        "POST", "/api/releases",
        {"rel_no": "REL-G", "rpt_no": "RPT-01", "signer": "值班员", "seal": "签", "status": "待验"},
        ck,
    )
    assert st == 200 and ok["item"]["rel_no"] == "REL-G"
    # 引用不存在的报告 -> 断链拒。
    st, rej = call(
        "POST", "/api/releases",
        {"rel_no": "REL-X", "rpt_no": "RPT-GHOST", "signer": "值班员", "seal": "签", "status": "待验"},
        ck,
    )
    assert st == 409 and rej["code"] == "MAG_GUARD_BROKEN_CHAIN"
    # 同键双开。
    st, dup = call(
        "POST", "/api/releases",
        {"rel_no": "REL-G", "rpt_no": "RPT-01", "signer": "值班员", "seal": "签", "status": "待验"},
        ck,
    )
    assert st == 409 and dup["code"] == "MAG_GUARD_DUP_KEY"
