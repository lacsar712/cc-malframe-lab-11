# -*- coding: utf-8 -*-
"""跨步闸口：坏魔数禁止跨过帧/解压/归档中游直接开校验写口。

硬性规则（入库工作台、校验附页、报告策略队列同锁）：
1. 校验写口必须沿 展档→解压→帧→样本 回溯，任一环节缺失/坏态/坏魔数即拒；
2. 报告写口必须沿 核验→展档→…→样本 回溯，坏头影子摘要不得对账成可出报；
3. 同一业务键进程内加锁，配合数据库唯一索引，双席并发只许一单落库；
4. 拒因使用稳定码，半包流式重放下切法不同、拒因码一致。
"""
from __future__ import annotations

import threading
from typing import Any

from db import connect

# 坏态：任何中游环节处于这些状态都不得跨步。
BAD_STATUSES = {"失败", "坏魔数", "截断", "越界"}
# 放行态（可推进现行灯）：白名单之外的中间态一律不视为走通。
GREEN_STATUSES = {"正式", "已完成", "已封", "已签发", "待验", "待展", "待开", "试解", "试用", "进行中"}

# 稳定拒因码（半包流式重放须逐字节复现同码）。
CODE_BAD_HEAD = "MAG_GUARD_BAD_HEAD"
CODE_BROKEN_CHAIN = "MAG_GUARD_BROKEN_CHAIN"
CODE_BAD_STAGE = "MAG_GUARD_BAD_STAGE"
CODE_DUP_KEY = "MAG_GUARD_DUP_KEY"

# MF01 魔数的十六进制前缀（"MF" = 4d 46）。
GOOD_MAGIC_PREFIX = "4d46"

_key_locks: dict[str, threading.RLock] = {}
_key_locks_guard = threading.Lock()


class GuardReject(Exception):
    """跨步闸口拒绝，携带稳定拒因码与中文拒因。"""

    def __init__(self, code: str, reason: str):
        super().__init__(reason)
        self.code = code
        self.reason = reason

    def payload(self) -> dict[str, str]:
        return {"error": self.reason, "code": self.code, "status": "失败"}


def key_lock(key: str):
    """同一业务键串行化，双席抢跨步核时第二席必须失败。"""
    with _key_locks_guard:
        lk = _key_locks.setdefault(str(key), threading.RLock())
    return lk


def _one(conn, table: str, key_field: str, key: str) -> dict[str, Any] | None:
    row = conn.execute(
        f"SELECT * FROM {table} WHERE {key_field} = ? ORDER BY id DESC LIMIT 1",
        (str(key),),
    ).fetchone()
    return dict(row) if row else None


def _magic_ok(magic_hex: Any) -> bool:
    m = str(magic_hex or "").strip().lower().replace("0x", "").replace(":", "")
    return bool(m) and m.startswith(GOOD_MAGIC_PREFIX)


def trace_for_sample(sample_tag: str) -> dict[str, Any]:
    """回溯样本侧：样本本身与挂在它名下的帧魔数。"""
    with connect() as conn:
        sample = _one(conn, "sample_inbound", "sample_tag", sample_tag)
        frames = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM frame_parse WHERE sample_tag=? ORDER BY id DESC",
                (str(sample_tag),),
            ).fetchall()
        ]
    return {"sample": sample, "frames": frames}


def trace_for_arc(arc_no: str) -> dict[str, Any]:
    """沿 展档→解压→帧→样本 回溯完整中游链路。"""
    trace: dict[str, Any] = {"arc_no": str(arc_no), "stages": {}}
    with connect() as conn:
        arc = _one(conn, "archive_expand", "arc_no", arc_no)
        trace["stages"]["archive"] = arc
        if not arc:
            return trace
        job = _one(conn, "inflate_job", "job_no", arc.get("job_no"))
        trace["stages"]["inflate"] = job
        if not job:
            return trace
        frame = _one(conn, "frame_parse", "frame_no", job.get("frame_no"))
        trace["stages"]["frame"] = frame
        if not frame:
            return trace
        sample = _one(conn, "sample_inbound", "sample_tag", frame.get("sample_tag"))
        trace["stages"]["sample"] = sample
    return trace


def trace_for_chk(chk_no: str) -> dict[str, Any]:
    """沿 核验→展档→…→样本 回溯。"""
    with connect() as conn:
        chk = _one(conn, "checksum_verify", "chk_no", chk_no)
    trace: dict[str, Any] = {"chk_no": str(chk_no), "stages": {"checksum": chk}}
    if not chk:
        return trace
    arc_trace = trace_for_arc(chk.get("arc_no"))
    trace["arc_no"] = arc_trace.get("arc_no")
    # 合并而非覆盖，保住 checksum 阶段。
    trace["stages"].update(arc_trace.get("stages", {}))
    return trace


def trace_for_rpt(rpt_no: str) -> dict[str, Any]:
    with connect() as conn:
        rpt = _one(conn, "fight_report", "rpt_no", rpt_no)
    trace: dict[str, Any] = {"rpt_no": str(rpt_no), "stages": {"report": rpt}}
    if not rpt:
        return trace
    chk_trace = trace_for_chk(rpt.get("chk_no"))
    trace["chk_no"] = chk_trace.get("chk_no")
    trace["stages"].update(chk_trace.get("stages", {}))
    return trace


def _reject_bad_or_missing(stage_name: str, row: dict[str, Any] | None, key_name: str) -> None:
    if not row:
        raise GuardReject(
            CODE_BROKEN_CHAIN,
            f"跨步拒绝：中游缺环（{stage_name} 按 {key_name} 查无记录），不得跳过编解码中游",
        )
    status = str(row.get("status") or "")
    if status in BAD_STATUSES:
        raise GuardReject(
            CODE_BAD_STAGE,
            f"跨步拒绝：{stage_name} 处于坏态「{status}」，须先走完中游再开校验",
        )


def guard_arc(arc_no: str) -> dict[str, Any]:
    """校验写口闸：坏魔数/断链/坏态一律拒绝，返回完整回溯轨迹。

    判定优先级固定：断链 → 坏魔数头 → 中游坏态，保证拒因码稳定可复现。
    """
    if not str(arc_no or "").strip():
        raise GuardReject(CODE_BROKEN_CHAIN, "跨步拒绝：展档单号为空，无法回溯中游")
    trace = trace_for_arc(arc_no)
    stages = trace["stages"]
    arc = stages.get("archive")
    job = stages.get("inflate")
    frame = stages.get("frame")
    sample = stages.get("sample")
    # 1) 中游缺环（断链）优先。
    if not arc:
        raise GuardReject(
            CODE_BROKEN_CHAIN,
            f"跨步拒绝：中游缺环（归档展开按 arc_no={arc_no} 查无记录），不得跳过编解码中游",
        )
    if not job:
        raise GuardReject(
            CODE_BROKEN_CHAIN,
            f"跨步拒绝：中游缺环（压缩解压按 job_no={arc.get('job_no')} 查无记录）",
        )
    if not frame:
        raise GuardReject(
            CODE_BROKEN_CHAIN,
            f"跨步拒绝：中游缺环（魔数帧解析按 frame_no={job.get('frame_no')} 查无记录）",
        )
    if not sample:
        raise GuardReject(
            CODE_BROKEN_CHAIN,
            f"跨步拒绝：中游缺环（样本入库按 sample_tag={frame.get('sample_tag')} 查无记录）",
        )
    # 2) 坏魔数头优先于普通坏态（题目首责：MAG-SKIP 坏头）。
    if not _magic_ok(frame.get("magic_hex")):
        raise GuardReject(
            CODE_BAD_HEAD,
            f"跨步拒绝：帧魔数 {frame.get('magic_hex')} 非 MF01（坏头），禁止跨步开校验写口",
        )
    # 3) 中游各环坏态。
    _reject_bad_or_missing("归档展开", arc, f"arc_no={arc_no}")
    _reject_bad_or_missing("压缩解压", job, "job_no")
    _reject_bad_or_missing("魔数帧解析", frame, "frame_no")
    if str(sample.get("status") or "") in BAD_STATUSES:
        raise GuardReject(
            CODE_BAD_STAGE,
            f"跨步拒绝：样本 {sample.get('sample_tag')} 仍处坏态「{sample.get('status')}」",
        )
    return trace


def guard_chk(chk_no: str) -> dict[str, Any]:
    """报告写口闸：核验单本身与其中游链路都必须干净。"""
    if not str(chk_no or "").strip():
        raise GuardReject(CODE_BROKEN_CHAIN, "跨步拒绝：核验单号为空，无法回溯中游")
    trace = trace_for_chk(chk_no)
    chk = trace["stages"].get("checksum")
    if not chk:
        raise GuardReject(
            CODE_BROKEN_CHAIN,
            f"跨步拒绝：核验单 {chk_no} 查无记录，报告策略不得对账无据摘要",
        )
    if str(chk.get("status") or "") in BAD_STATUSES:
        raise GuardReject(
            CODE_BAD_STAGE,
            f"跨步拒绝：核验单 {chk_no} 处于坏态「{chk.get('status')}」，不得出报",
        )
    guard_arc(chk.get("arc_no"))
    return trace


def guard_sample_promote(sample_tag: str, new_status: str) -> None:
    """入库工作台锁：坏头样本在中游未走通前禁止翻成可推进现行灯。"""
    if str(new_status or "") in BAD_STATUSES:
        return  # 标记坏态本身永远允许
    info = trace_for_sample(sample_tag)
    sample = info.get("sample")
    if not sample:
        raise GuardReject(CODE_BROKEN_CHAIN, f"跨步拒绝：样本 {sample_tag} 查无记录")
    head_bad = str(sample.get("status") or "") in BAD_STATUSES
    magic_bad = any(not _magic_ok(f.get("magic_hex")) for f in info.get("frames", []))
    frame_bad = any(str(f.get("status") or "") in BAD_STATUSES for f in info.get("frames", []))
    if head_bad or magic_bad or frame_bad:
        raise GuardReject(
            CODE_BAD_HEAD,
            "跨步拒绝：坏头样本的帧/解压/归档中游尚未走通，禁止翻为可推进状态",
        )


def verdict_for_arc(arc_no: str) -> dict[str, Any]:
    """非抛出式判定，供页面徽标与对账使用（坏头徽与可核徽互斥）。"""
    try:
        trace = guard_arc(arc_no)
    except GuardReject as exc:
        return {"verdict": "blocked", "badge": "坏头", "code": exc.code, "reason": exc.reason, "trace": None}
    return {
        "verdict": "open",
        "badge": "可核",
        "code": "",
        "reason": "中游已走通，可推进现行灯",
        "trace": trace,
    }


def verdict_for_chk(chk_no: str) -> dict[str, Any]:
    try:
        trace = guard_chk(chk_no)
    except GuardReject as exc:
        return {"verdict": "blocked", "badge": "坏头", "code": exc.code, "reason": exc.reason, "trace": None}
    return {
        "verdict": "open",
        "badge": "可核",
        "code": "",
        "reason": "核验有据且中游干净，可推进出报",
        "trace": trace,
    }


def guard_rpt(rpt_no: str) -> dict[str, Any]:
    """放行写口闸：报告本身及其下游整条中游都必须干净。"""
    if not str(rpt_no or "").strip():
        raise GuardReject(CODE_BROKEN_CHAIN, "跨步拒绝：报告单号为空，无法回溯中游")
    trace = trace_for_rpt(rpt_no)
    rpt = trace["stages"].get("report")
    if not rpt:
        raise GuardReject(
            CODE_BROKEN_CHAIN,
            f"跨步拒绝：报告 {rpt_no} 查无记录，放行签发无据",
        )
    if str(rpt.get("status") or "") in BAD_STATUSES:
        raise GuardReject(
            CODE_BAD_STAGE,
            f"跨步拒绝：报告 {rpt_no} 处于坏态「{rpt.get('status')}」，不得签发",
        )
    guard_chk(rpt.get("chk_no"))
    return trace


def verdict_for_sample(sample_tag: str) -> dict[str, Any]:
    info = trace_for_sample(sample_tag)
    sample = info.get("sample")
    if not sample:
        return {
            "verdict": "blocked",
            "badge": "坏头",
            "code": CODE_BROKEN_CHAIN,
            "reason": "样本查无记录",
            "trace": None,
        }
    head_bad = str(sample.get("status") or "") in BAD_STATUSES
    magic_bad = any(not _magic_ok(f.get("magic_hex")) for f in info.get("frames", []))
    frame_bad = any(str(f.get("status") or "") in BAD_STATUSES for f in info.get("frames", []))
    if head_bad or magic_bad or frame_bad:
        code = CODE_BAD_HEAD if (head_bad or magic_bad) else CODE_BAD_STAGE
        return {
            "verdict": "blocked",
            "badge": "坏头",
            "code": code,
            "reason": "坏头未走完中游，跨步锁闭合中",
            "trace": info,
        }
    return {
        "verdict": "open",
        "badge": "可核",
        "code": "",
        "reason": "中游已走通，可推进现行灯",
        "trace": info,
    }


def reconcile() -> dict[str, Any]:
    """三册账实对账：入库主册 ↔ 校验边 ↔ 报告策略边。"""
    with connect() as conn:
        samples = [dict(r) for r in conn.execute("SELECT * FROM sample_inbound ORDER BY id").fetchall()]
        checks = [dict(r) for r in conn.execute("SELECT * FROM checksum_verify ORDER BY id").fetchall()]
        reports = [dict(r) for r in conn.execute("SELECT * FROM fight_report ORDER BY id").fetchall()]

    blocked_samples: list[dict[str, Any]] = []
    for s in samples:
        v = verdict_for_sample(s["sample_tag"])
        if v["verdict"] == "blocked":
            blocked_samples.append({"key": s["sample_tag"], "code": v["code"], "reason": v["reason"]})

    shadow_checks: list[dict[str, Any]] = []
    open_checks: list[dict[str, Any]] = []
    for c in checks:
        v = verdict_for_arc(c.get("arc_no"))
        item = {"key": c["chk_no"], "arc_no": c.get("arc_no"), "code": v["code"], "reason": v["reason"]}
        (shadow_checks if v["verdict"] == "blocked" else open_checks).append(item)

    false_green_reports: list[dict[str, Any]] = []
    open_reports: list[dict[str, Any]] = []
    for r in reports:
        v = verdict_for_chk(r.get("chk_no"))
        item = {"key": r["rpt_no"], "chk_no": r.get("chk_no"), "code": v["code"], "reason": v["reason"]}
        (false_green_reports if v["verdict"] == "blocked" else open_reports).append(item)

    consistent = not (blocked_samples or shadow_checks or false_green_reports)
    return {
        "title": "三册账实对账",
        "consistent": consistent,
        "ledgers": {
            "samples": {"total": len(samples), "blocked": len(blocked_samples)},
            "checksums": {
                "total": len(checks),
                "formal": len(open_checks),
                "shadow": len(shadow_checks),
            },
            "reports": {
                "total": len(reports),
                "open": len(open_reports),
                "false_green": len(false_green_reports),
            },
        },
        "pages": {
            "samples": {"red": bool(blocked_samples), "items": blocked_samples},
            "checksums": {"red": bool(shadow_checks), "items": shadow_checks},
            "reports": {"red": bool(false_green_reports), "items": false_green_reports},
        },
        "rule": "坏头影子摘要不得跳过中游当正式；任一页面对不上即亮红",
    }


def guard_map() -> dict[str, Any]:
    """供三页渲染互斥徽标：坏头徽与可核徽永不并写。"""
    with connect() as conn:
        samples = [dict(r) for r in conn.execute("SELECT sample_tag FROM sample_inbound ORDER BY id").fetchall()]
        checks = [dict(r) for r in conn.execute("SELECT chk_no, arc_no FROM checksum_verify ORDER BY id").fetchall()]
        reports = [dict(r) for r in conn.execute("SELECT rpt_no, chk_no FROM fight_report ORDER BY id").fetchall()]
    return {
        "samples": {s["sample_tag"]: verdict_for_sample(s["sample_tag"]) for s in samples},
        "checksums": {c["chk_no"]: verdict_for_arc(c["arc_no"]) for c in checks},
        "reports": {r["rpt_no"]: verdict_for_chk(r["chk_no"]) for r in reports},
    }
