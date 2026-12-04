"""
超窗待补验收夹具 —— 共享测试台（不含 pytest 依赖，可被 runner 直接 import）。

术语映射（题面黑话 -> 本系统 API / 页面）：
  策略页      GET/POST /api/策略页        （replay_window_sec = 补传窗秒）
  断线签      GET      /api/断线签        （online/since/pending = 离线与待补积压）
  端名册      GET/POST /api/端名册[/在线|/离线]
  入缓条      GET/POST /api/入缓条        （buffer_rows.status: 待补/在缓/已发/作废...）
  补传窗      GET      /api/补传窗        （窗秒旁读 + 待补清单）
  补传推送    POST     /api/补传窗/推送   （与改窗秒是两个独立控件/路由）
  回执核      GET/POST /api/回执核
  水位读      GET      /api/水位读        （depth 只数 在缓/待补）
  对读脊      GET      /api/对读脊        （投影文案，只读，不得替代作废裁决）
  背压骨/稀样骨/半缓途：本拍只旁读，不得插手超窗命运
  脊端甲=device 1（种子名“脊端甲”），脊端乙=device 2

铁律：
  1. 测试只能用本文件的 HTTP 动词造数/改窗/推送，禁止直写 buffer_rows.at（库龄）。
  2. 窗外行只能经“离线 -> 入缓条真实入口 -> 再把窗秒拧过期”造出。
  3. 计时器/过期扫描如何实现不在本夹具范围；窗秒拧小/拧负只是旁读输入。
"""
from __future__ import annotations

import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_BACKEND = ROOT / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import app.db as db_mod  # noqa: E402
from app.routers import api as api_router  # noqa: E402
from app.seed import seed_if_empty  # noqa: E402

# 作废侧允许的终态标记；保留侧不得出现该标记。
VOID_MARK = "作废"
PENDING = "待补"
SENT = "已发"

# 窗内对照袋使用的小窗与老化秒数：窗外行年龄严格大于窗秒，窗内行入缓后立即推送。
MIX_WINDOW_SEC = 2
MIX_AGE_SEC = 2.3


class Ridge:
    """对着真实 FastAPI 路由起的内存 HTTP 客户端；每个 db 文件一套独立库。"""

    def __init__(self, db_path: str | Path):
        # connect() 在调用时解析 db 模块全局，改这里即可让全部路由换库。
        db_mod.DB_PATH = str(db_path)
        seed_if_empty()
        app = FastAPI()
        app.include_router(api_router.router, prefix="/api")
        self.client = TestClient(app)
        self.db_path = str(db_path)

    # ---- 低层 HTTP（200 才解 JSON；失败用 raw 拿响应） ----
    def get(self, path: str):
        r = self.client.get("/api" + path)
        assert r.status_code == 200, f"GET {path} -> {r.status_code} {r.text}"
        return r.json()

    def post(self, path: str, body: dict | None = None):
        r = self.post_raw(path, body)
        assert r.status_code == 200, f"POST {path} -> {r.status_code} {r.text}"
        return r.json()

    def post_raw(self, path: str, body: dict | None = None):
        return self.client.post("/api" + path, json=body or {})

    # ---- 领域动词（全部真实入口） ----
    def policy(self) -> dict:
        return self.get("/策略页")

    def set_window(self, window_sec: int):
        return self.post("/策略页", {"replay_window_sec": int(window_sec)})

    def set_policy_raw(self, **fields):
        return self.post_raw("/策略页", fields)

    def replay(self) -> dict:
        return self.get("/补传窗")

    def push(self, device_id: int):
        return self.post("/补传窗/推送", {"device_id": int(device_id)})

    def push_raw(self, device_id: int):
        return self.post_raw("/补传窗/推送", {"device_id": int(device_id)})

    def buffer(self) -> list[dict]:
        return self.get("/入缓条")

    def ingest(self, device_id: int, payload: str) -> dict:
        return self.post("/入缓条", {"device_id": int(device_id), "payload": payload})

    def offline(self, device_id: int):
        return self.post("/端名册/离线", {"device_id": int(device_id)})

    def online(self, device_id: int):
        return self.post("/端名册/在线", {"device_id": int(device_id)})

    def devices(self) -> list[dict]:
        return self.get("/端名册")

    def disconnects(self) -> list[dict]:
        return self.get("/断线签")

    def acks(self) -> list[dict]:
        return self.get("/回执核")

    def watermark(self) -> dict:
        return self.get("/水位读")

    def verify(self) -> dict:
        return self.get("/对读脊")

    def events(self) -> list[dict]:
        return self.get("/事件")

    def half_start(self, device_id: int, payload: str):
        return self.post("/半缓途/开始", {"device_id": int(device_id), "payload": payload})

    def half_list(self) -> list[dict]:
        return self.get("/半缓途")

    def backpressure(self):
        return self.get("/背压骨")

    def downsample(self):
        return self.get("/稀样骨")

    # ---- 派生读数 ----
    def row_status(self, device_id: int) -> dict[int, str]:
        return {
            int(b["seq"]): b["status"]
            for b in self.buffer()
            if int(b["device_id"]) == int(device_id)
        }

    def ack_seqs(self, device_id: int) -> set[int]:
        return {
            int(a["seq"])
            for a in self.acks()
            if int(a["device_id"]) == int(device_id)
        }

    def pending_count(self, device_id: int) -> int:
        return sum(
            1
            for b in self.buffer()
            if int(b["device_id"]) == int(device_id) and b["status"] == PENDING
        )

    def disc_pending(self, device_id: int) -> int:
        for d in self.disconnects():
            if int(d["device_id"]) == int(device_id):
                return int(d["pending"])
        raise KeyError(device_id)

    def device_name(self, device_id: int) -> str:
        for d in self.devices():
            if int(d["id"]) == int(device_id):
                return d["name"]
        raise KeyError(device_id)


def snapshot(rg: Ridge) -> dict:
    """同窗快照：四格核对所需数字必须取自同一时刻的一组读数。"""
    buf = rg.buffer()
    acks = rg.acks()
    disc = {int(d["device_id"]): d for d in rg.disconnects()}
    pol = rg.policy()
    rep = rg.replay()
    wm = rg.watermark()
    status = {(int(b["device_id"]), int(b["seq"])): b["status"] for b in buf}
    ack_by_dev: dict[int, set[int]] = {}
    for a in acks:
        ack_by_dev.setdefault(int(a["device_id"]), set()).add(int(a["seq"]))
    pending_per_dev = Counter(
        int(b["device_id"]) for b in buf if b["status"] == PENDING
    )
    return {
        "status": status,
        "ack_by_dev": ack_by_dev,
        "ack_total": len(acks),
        "pending_per_dev": dict(pending_per_dev),
        "disc_pending": {dev: int(d["pending"]) for dev, d in disc.items()},
        "window_policy": int(pol["replay_window_sec"]),
        "window_replay": int(rep["replay_window_sec"]),
        "replay_pending_keys": sorted(
            (int(b["device_id"]), int(b["seq"])) for b in rep["pending"]
        ),
        "depth": int(wm["depth"]),
    }


def make_outside_rows(rg: Ridge, device_id: int, n: int, tag: str,
                      window_sec: int = -60) -> list[int]:
    """真实入口造窗外行：离线（若未离）-> 入缓条 n 条 -> 拧窗秒使其超窗。"""
    dev = next(d for d in rg.devices() if int(d["id"]) == device_id)
    if dev["online"] == "是":
        rg.offline(device_id)
    seqs = []
    for i in range(n):
        r = rg.ingest(device_id, f"{tag}-{i + 1}")
        assert r["status"] == PENDING, f"离线入缓应落待补，实际 {r}"
        seqs.append(int(r["seq"]))
    # 窗秒拧成负值：任何非负库龄都严格超窗，且不依赖计时器实现。
    rg.set_window(window_sec)
    return seqs


def make_inwindow_rows(rg: Ridge, device_id: int, n: int, tag: str,
                       window_sec: int) -> list[int]:
    """窗内行：先把窗秒撑大，再立即入缓，行龄近似 0。"""
    rg.set_window(window_sec)
    seqs = []
    for i in range(n):
        r = rg.ingest(device_id, f"{tag}-in-{i + 1}")
        assert r["status"] == PENDING
        seqs.append(int(r["seq"]))
    return seqs


def analyze_push(rg: Ridge, device_id: int, outside: list[int],
                 inwindow: list[int], pre: dict, post: dict,
                 push_http_ok: bool, push_sent) -> dict:
    """
    互斥裁决。只认三类事实：
      - 窗外行是否拿到新成功回执（ack 增量）
      - 窗外行终态是否还停在“待补”
      - 窗内行是否无论哪侧都正常送出（排除“一过期全局停推”）
    """
    outside = sorted(outside)
    inwindow = sorted(inwindow)
    ack_before = pre["ack_by_dev"].get(device_id, set())
    ack_after = post["ack_by_dev"].get(device_id, set())
    ack_delta = sorted(ack_after - ack_before)
    outside_acked = sorted(set(outside) & set(ack_delta))
    outside_still_pending = [
        s for s in outside if post["status"].get((device_id, s)) == PENDING
    ]
    outside_final = {s: post["status"].get((device_id, s)) for s in outside}
    inwindow_final = {s: post["status"].get((device_id, s)) for s in inwindow}
    inwindow_acked = sorted(set(inwindow) & set(ack_delta))

    problems: list[str] = []

    # 通用不变量：两臂都必须成立。
    if not push_http_ok:
        problems.append("补传推送钮未能触发（HTTP 非 2xx）")
    for s in inwindow:
        if inwindow_final.get(s) != SENT or s not in ack_delta:
            problems.append(f"窗内行 seq={s} 未送出/无回执，疑似一过期就全局停推")
    # 断线签积压必须与实际待补条数对得上（全端分格，甲的动作不得弄乱乙的格子）
    for dev, disc_pending in post["disc_pending"].items():
        actual_pending_dev = post["pending_per_dev"].get(dev, 0)
        if int(disc_pending) != actual_pending_dev:
            problems.append(
                f"断线签端{dev} pending={disc_pending} 与实际待补 {actual_pending_dev} 对不上"
            )
    actual_pending = post["pending_per_dev"].get(device_id, 0)
    # 水位深度只数 在缓/待补；离缓行数必须能被 已发+作废 解释。
    left_buffer = [
        (dev, seq)
        for (dev, seq), st in pre["status"].items()
        if st in ("在缓", PENDING) and post["status"].get((dev, seq)) not in ("在缓", PENDING)
    ]
    explained = 0
    for dev, seq in left_buffer:
        st = post["status"].get((dev, seq))
        if st == SENT and seq in post["ack_by_dev"].get(dev, set()):
            explained += 1
        elif st == VOID_MARK and seq not in post["ack_by_dev"].get(dev, set()):
            explained += 1
        else:
            problems.append(f"离缓行 ({dev},{seq}) 终态={st} 无法对账（非已发带回执/非作废无回执）")
    depth_drop = pre["depth"] - post["depth"]
    if depth_drop != len(left_buffer):
        problems.append(f"水位深度降 {depth_drop} 与离缓行数 {len(left_buffer)} 不符")

    # 臂判定（互斥）：逐行归类，任何一行不属单一臂即整批 inconsistent。
    keep_like, void_like, pending_like, bad = [], [], [], []
    for s in outside:
        acked = s in ack_delta
        final = outside_final.get(s)
        if acked and final == VOID_MARK:
            bad.append(s)
            problems.append(f"窗外行 seq={s} 标作废却凭空多出成功回执（两套账）")
        elif acked and final == SENT:
            keep_like.append(s)
        elif not acked and final == VOID_MARK:
            void_like.append(s)
        elif not acked and final == PENDING:
            pending_like.append(s)
        else:
            bad.append(s)
            problems.append(f"窗外行 seq={s} 终态={final}/有无回执={acked}，不属任何一臂")

    if bad:
        arm = "inconsistent"
    elif keep_like and (void_like or pending_like):
        arm = "inconsistent"
        problems.append(
            f"同批窗外行出现保留{keep_like}与作废/残留{void_like or pending_like}，臂不互斥"
        )
    elif keep_like:
        arm = "keep"
    elif void_like and not pending_like:
        arm = "void"
    elif pending_like and not void_like:
        arm = "inconsistent"
        problems.append("窗外行既没送出也没作废，永久挂待补，两臂都不成立")
    else:
        arm = "inconsistent"
        problems.append(f"窗外行作废与残留混杂，无法归一侧：{outside_final}")

    # 臂内专项不变量。
    if arm == "keep":
        for s in outside:
            if outside_final.get(s) != SENT:
                problems.append(f"[保留侧] 窗外行 seq={s} 终态 {outside_final.get(s)}，必须仍可推送并落已发")
            if s not in ack_delta:
                problems.append(f"[保留侧] 窗外行 seq={s} 缺补传成功回执")
            if outside_final.get(s) == VOID_MARK:
                problems.append(f"[保留侧] 窗外行 seq={s} 被误作废")
        if actual_pending != 0:
            problems.append(f"[保留侧] 推送后仍残留待补 {actual_pending} 条")
    if arm == "void":
        for s in outside:
            if s in ack_delta:
                problems.append(f"[作废侧] 窗外行 seq={s} 凭空多出成功回执")
            if outside_final.get(s) != VOID_MARK:
                problems.append(f"[作废侧] 窗外行 seq={s} 终态 {outside_final.get(s)}，必须明确作废")
        # 入缓条/补传窗都不得再把窗外行当可推待补。
        if (device_id, outside[0]) in post["replay_pending_keys"]:
            problems.append("[作废侧] 补传窗仍把窗外行列为可推待补")
        if push_sent is not None and int(push_sent) != len(inwindow):
            problems.append(f"[作废侧] sent={push_sent} 应只含窗内行 {len(inwindow)} 条")

    return {
        "arm": arm,
        "problems": problems,
        "ack_delta": ack_delta,
        "outside_acked": outside_acked,
        "outside_final": outside_final,
        "inwindow_final": inwindow_final,
        "inwindow_acked": inwindow_acked,
        "actual_pending_after": actual_pending,
        "depth_drop": depth_drop,
        "left_buffer": left_buffer,
        "explained": explained,
    }


def four_grids(rg: Ridge, device_id: int, pending_before_expiry: int,
               pending_after_expiry: int, push_payload, ack_delta_count: int) -> dict:
    """四格同窗：过期前待补 / 过期后待补 / 推送成败 / 回执增量。"""
    return {
        "device": rg.device_name(device_id),
        "expired_before_pending": pending_before_expiry,
        "expired_after_pending": pending_after_expiry,
        "push": push_payload,
        "ack_delta": ack_delta_count,
    }


def sleep_for_age():
    time.sleep(MIX_AGE_SEC)
