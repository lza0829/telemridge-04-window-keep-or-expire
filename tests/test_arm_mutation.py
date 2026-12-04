"""
变异验证（不进默认套件，见 pytest.ini 的 addopts 排除规则）。

目的：证明互斥夹具“长了牙”——
  1. 一个正确的作废侧实现应被判 void 且无 problem；
  2. 四种错账实现必须被咬红；
  3. TELEMRIDGE_EXPIRY_ARM 钉死开关方向正确。

运行：.venv/bin/python -m pytest tests/test_arm_mutation.py -v
"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from pydantic import BaseModel

import app.routers.api as api_mod
from app.db import db
from app.services import telem
from app.services.common import now

from conftest import assert_arm
from harness import PENDING, SENT, VOID_MARK, Ridge, analyze_push, make_outside_rows, snapshot

pytestmark = pytest.mark.mutation  # 默认套件排除；-m mutation 显式开

JIA = 1
YI = 2


class _Dev(BaseModel):
    device_id: int


def _void_correct(conn, device_id: int) -> dict:
    """正确作废侧：超窗 -> 作废且无回执；窗内 -> 已发带回执；账全对。"""
    pol = telem.get_policy(conn)
    win = int(pol["replay_window_sec"])
    cur = now()
    rows = conn.execute(
        "SELECT * FROM buffer_rows WHERE device_id=? AND status=? ORDER BY seq",
        (device_id, PENDING),
    ).fetchall()
    sent = 0
    for r in rows:
        age = _age_sec(r["at"], cur)
        if age > win:
            conn.execute("UPDATE buffer_rows SET status=? WHERE id=?", (VOID_MARK, r["id"]))
            continue
        conn.execute("UPDATE buffer_rows SET status=? WHERE id=?", (SENT, r["id"]))
        conn.execute(
            "INSERT INTO acks(device_id, seq, cloud_ref, at) VALUES (?,?,?,?)",
            (r["device_id"], r["seq"], f"补传-{r['seq']}", cur),
        )
        sent += 1
    remaining = conn.execute(
        "SELECT COUNT(*) AS c FROM buffer_rows WHERE device_id=? AND status=?",
        (device_id, PENDING),
    ).fetchone()["c"]
    conn.execute(
        "UPDATE disconnects SET pending=?, since=NULL WHERE device_id=?",
        (remaining, device_id),
    )
    conn.execute(
        "UPDATE devices SET online='是', last_seen=? WHERE id=?", (cur, device_id)
    )
    telem.refresh_verify(conn)
    return {"ok": True, "sent": sent}


def _age_sec(at: str, cur: str) -> float:
    from datetime import datetime

    def parse(s):
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ")

    return (parse(cur) - parse(at)).total_seconds()


def _client_with_patch(monkeypatch, db_file, fn) -> Ridge:
    """起一套独立库，并把 /补传窗/推送 整条路由换成变异实现；用例结束自动还原。"""
    rg = Ridge(db_file)
    router = api_mod.router
    target_idx = next(
        i for i, r in enumerate(router.routes)
        if getattr(r, "path", "").endswith("/补传窗/推送")
    )

    def endpoint(body: _Dev):
        with db() as conn:
            return fn(conn, body.device_id)

    new_routes = list(router.routes)
    new_routes[target_idx] = APIRoute("/补传窗/推送", endpoint, methods=["POST"])
    # setattr 会在 teardown 自动把 routes 还原成原始列表，变异不泄漏到其他用例
    monkeypatch.setattr(router, "routes", new_routes)

    app = FastAPI()
    app.include_router(router, prefix="/api")
    rg.client = type(rg.client)(app)
    return rg


def _run(rg: Ridge):
    rg.offline(JIA)
    seqs = make_outside_rows(rg, JIA, 4, "变异", window_sec=-60)
    pre = snapshot(rg)
    http = rg.push_raw(JIA)
    post = snapshot(rg)
    return analyze_push(
        rg, JIA, seqs, [], pre, post, http.status_code == 200,
        http.json().get("sent") if http.status_code == 200 else None,
    )


def test_correct_void_implementation_accepted(monkeypatch, tmp_path):
    rg = _client_with_patch(monkeypatch, tmp_path / "m1.db", _void_correct)
    verdict = _run(rg)
    assert verdict["arm"] == "void"
    assert verdict["problems"] == []
    # 作废侧自身账：四条全作废、零回执、积压归零
    assert all(st == VOID_MARK for st in verdict["outside_final"].values())
    assert verdict["ack_delta"] == []
    assert rg.disc_pending(JIA) == 0


def test_mutation_void_row_silently_deleted_is_red(monkeypatch, tmp_path):
    """错账：超窗行直接物理删除而非明确作废 -> 终态对不上，必须红。"""

    def fn(conn, device_id):
        rows = conn.execute(
            "SELECT id FROM buffer_rows WHERE device_id=? AND status=?",
            (device_id, PENDING),
        ).fetchall()
        for r in rows:
            conn.execute("DELETE FROM buffer_rows WHERE id=?", (r["id"],))
        conn.execute("UPDATE disconnects SET pending=0, since=NULL WHERE device_id=?", (device_id,))
        telem.refresh_verify(conn)
        return {"ok": True, "sent": 0}

    rg = _client_with_patch(monkeypatch, tmp_path / "m2.db", fn)
    verdict = _run(rg)
    assert verdict["arm"] == "inconsistent"
    assert any("脱离待补但终态不是" in p or "无法对账" in p for p in verdict["problems"])


def test_mutation_void_but_ack_still_created_is_red(monkeypatch, tmp_path):
    """错账：标了作废却仍凭空落成功回执 -> 作废侧铁律被破，必须红。"""

    def fn(conn, device_id):
        rows = conn.execute(
            "SELECT * FROM buffer_rows WHERE device_id=? AND status=?",
            (device_id, PENDING),
        ).fetchall()
        for r in rows:
            conn.execute("UPDATE buffer_rows SET status=? WHERE id=?", (VOID_MARK, r["id"]))
            conn.execute(
                "INSERT INTO acks(device_id, seq, cloud_ref, at) VALUES (?,?,?,?)",
                (r["device_id"], r["seq"], f"补传-{r['seq']}", now()),
            )
        conn.execute("UPDATE disconnects SET pending=0, since=NULL WHERE device_id=?", (device_id,))
        telem.refresh_verify(conn)
        return {"ok": True, "sent": 0}

    rg = _client_with_patch(monkeypatch, tmp_path / "m3.db", fn)
    verdict = _run(rg)
    assert any("凭空多出成功回执" in p for p in verdict["problems"])


def test_mutation_global_stop_after_expiry_is_red(monkeypatch, tmp_path):
    """错账：一过期就全局停推——同屏窗内行也不送，必须红。"""

    def fn(conn, device_id):
        # 什么都不送，待补原样留着，模拟全局停推
        return {"ok": True, "sent": 0}

    rg = _client_with_patch(monkeypatch, tmp_path / "m4.db", fn)
    # 先造窗外 4 条，再撑大窗造窗内 4 条
    rg.offline(JIA)
    outside = make_outside_rows(rg, JIA, 4, "停推-外", window_sec=-60)
    rg.set_window(999)
    inside = [rg.ingest(JIA, f"停推-内-{i}")["seq"] for i in range(4)]
    pre = snapshot(rg)
    rg.push_raw(JIA)
    post = snapshot(rg)
    verdict = analyze_push(rg, JIA, outside, inside, pre, post, True, 0)
    assert any("全局停推" in p for p in verdict["problems"])


def test_mutation_clears_yi_pending_is_red(monkeypatch, tmp_path):
    """错账：甲作废时误清乙的断线积压分格，必须红。"""

    def fn(conn, device_id):
        result = _void_correct(conn, device_id)
        # 顺手把乙也清零（典型跨端误清）
        conn.execute("UPDATE disconnects SET pending=0 WHERE device_id=?", (YI,))
        return result

    rg = _client_with_patch(monkeypatch, tmp_path / "m5.db", fn)
    rg.offline(JIA)
    rg.offline(YI)
    jia = make_outside_rows(rg, JIA, 4, "甲", window_sec=-60)
    yi = make_outside_rows(rg, YI, 3, "乙", window_sec=-60)
    pre = snapshot(rg)
    rg.push_raw(JIA)
    post = snapshot(rg)
    # 乙行还在待补，但 disconnects.pending 被清成 0 -> 分格对不上
    assert rg.pending_count(YI) == 3
    assert rg.disc_pending(YI) == 0
    verdict = analyze_push(rg, JIA, jia, [], pre, post, True, 0)
    assert any("断线签端" in p and "对不上" in p for p in verdict["problems"])
    assert all(s in yi for s in yi)


def test_arm_pin_switch(monkeypatch, tmp_path):
    """钉死开关：pin=void 时保留侧实现必须红，pin=keep 时作废侧实现必须红。"""
    import conftest

    # 当前真实产品行为（保留侧）
    rg_keep = Ridge(tmp_path / "keep.db")
    rg_keep.offline(JIA)
    seqs = make_outside_rows(rg_keep, JIA, 3, "pin", window_sec=-60)
    pre = snapshot(rg_keep)
    rg_keep.push_raw(JIA)
    v_keep = analyze_push(rg_keep, JIA, seqs, [], pre, snapshot(rg_keep), True, 3)

    monkeypatch.setattr(conftest, "ARM_PIN", "void")
    with pytest.raises(AssertionError):
        assert_arm(v_keep)  # 钉死作废，产品却保留 -> 红

    # 正确作废侧实现
    rg_void = _client_with_patch(monkeypatch, tmp_path / "v.db", _void_correct)
    v_void = _run(rg_void)
    monkeypatch.setattr(conftest, "ARM_PIN", "keep")
    with pytest.raises(AssertionError):
        assert_arm(v_void)  # 钉死保留，实现却作废 -> 红

    monkeypatch.setattr(conftest, "ARM_PIN", "void")
    assert assert_arm(v_void) == "void"
