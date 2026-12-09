# -*- coding: utf-8 -*-
from __future__ import annotations
import struct
import zlib
from pathlib import Path
from db import connect, ensure_db, now_iso
from auth import ensure_users

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _fixture_bytes() -> dict[str, bytes]:
    good_payload = b"hello-malframe-probe"
    good_frame = b"MF01" + struct.pack(">I", len(good_payload)) + good_payload
    bad_magic = b"XX99" + b"\x00" * 20
    truncated = b"MF01" + struct.pack(">I", 999)
    zlib_body = zlib.compress(b"zlib-inflate-probe")
    nested = (
        b"NB"
        + struct.pack(">II", 12, len(good_frame))
        + good_frame
        + b"\x00" * 4
    )
    bomb_blob = (b"BOMB" * 16) * 8
    bombish = zlib.compress(bomb_blob)
    return {
        "good_frame.bin": good_frame,
        "bad_magic.bin": bad_magic,
        "truncated.bin": truncated,
        "nested_probe.bin": nested,
        "zlib_bombish.bin": bombish,
    }


def ensure_fixtures() -> None:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    for name, blob in _fixture_bytes().items():
        # 真实字节落盘，供页面 hex 预览与半包流式复现。
        path = FIXTURES / name
        if path.exists():
            continue
        path.write_bytes(blob)


def seed_data() -> None:
    ensure_users()
    ensure_db()
    ensure_fixtures()
    with connect() as conn:
        n = conn.execute("SELECT COUNT(*) AS c FROM sample_inbound").fetchone()["c"]
        if n:
            return
        ts = now_iso()
        conn.execute(
            "INSERT INTO sample_inbound(sample_tag, blob_kind, size_bytes, fixture_path, status, note, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            ["SMP-DRAFT", "原始流", 128.0, str(FIXTURES / "good_frame.bin"), "草稿", "seed-good", "seeder", ts, ts],
        )
        conn.execute(
            "INSERT INTO sample_inbound(sample_tag, blob_kind, size_bytes, fixture_path, status, note, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            ["SMP-BADMAG", "畸形流", 24.0, str(FIXTURES / "bad_magic.bin"), "坏魔数", "seed-bad-magic", "seeder", ts, ts],
        )
        conn.execute(
            "INSERT INTO sample_inbound(sample_tag, blob_kind, size_bytes, fixture_path, status, note, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            ["SMP-TRUNC", "截断帧", 8.0, str(FIXTURES / "truncated.bin"), "截断", "seed-truncated", "seeder", ts, ts],
        )
        conn.execute(
            "INSERT INTO sample_inbound(sample_tag, blob_kind, size_bytes, fixture_path, status, note, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            ["SMP-TRIAL", "试用包", 256.0, str(FIXTURES / "nested_probe.bin"), "试解", "seed-trial", "seeder", ts, ts],
        )
        conn.execute(
            "INSERT INTO sample_inbound(sample_tag, blob_kind, size_bytes, fixture_path, status, note, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            ["SMP-FAIL", "炸弹样", 512.0, str(FIXTURES / "zlib_bombish.bin"), "失败", "seed-bomb", "seeder", ts, ts],
        )
        # 好头走通链：帧（MF01）→ 解压 → 归档，可开核验。
        conn.execute(
            "INSERT INTO frame_parse(frame_no, sample_tag, magic_hex, payload_len, status, note, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            ["FRM-01", "SMP-DRAFT", "4d463031", 20.0, "正式", "seed-frame-ok", "seeder", ts, ts],
        )
        conn.execute(
            "INSERT INTO inflate_job(job_no, frame_no, algo, ratio, status, note, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            ["INF-01", "FRM-01", "zlib", 2.5, "正式", "seed-inflate-ok", "seeder", ts, ts],
        )
        conn.execute(
            "INSERT INTO archive_expand(arc_no, job_no, inner_count, depth, status, note, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            ["ARC-01", "INF-01", 1.0, 2.0, "正式", "seed-archive-ok", "seeder", ts, ts],
        )
        # 坏头断链：坏魔数帧 → 坏态解压 → 坏态归档。跨步锁下永远开不到核验。
        conn.execute(
            "INSERT INTO frame_parse(frame_no, sample_tag, magic_hex, payload_len, status, note, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            ["FRM-BAD", "SMP-BADMAG", "58583939", 20.0, "坏魔数", "seed-frame-bad-head", "seeder", ts, ts],
        )
        conn.execute(
            "INSERT INTO inflate_job(job_no, frame_no, algo, ratio, status, note, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            ["INF-BAD", "FRM-BAD", "zlib", 0.0, "失败", "seed-inflate-blocked", "seeder", ts, ts],
        )
        conn.execute(
            "INSERT INTO archive_expand(arc_no, job_no, inner_count, depth, status, note, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            ["ARC-BAD", "INF-BAD", 0.0, 0.0, "失败", "seed-archive-blocked", "seeder", ts, ts],
        )
        conn.execute(
            "INSERT INTO checksum_verify(chk_no, arc_no, algo, expect_hex, got_hex, status, note, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            ["CHK-01", "ARC-01", "sha256", "ab" * 32, "cd" * 32, "待验", "seed-chk", "seeder", ts, ts],
        )
        conn.execute(
            "INSERT INTO fight_report(rpt_no, chk_no, score, verdict, status, note, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            ["RPT-01", "CHK-01", 88.0, "部分通过", "草稿", "seed-rpt", "seeder", ts, ts],
        )
        conn.execute(
            "INSERT INTO release_sign(rel_no, rpt_no, signer, seal, status, note, actor, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            ["REL-01", "RPT-01", "值班员", "未签", "草稿", "seed-rel", "seeder", ts, ts],
        )
        conn.commit()
