"""
主验收：超窗待补两臂互斥。

覆盖：
  主袋        —— 固定开跑顺序八步，窗外半4（甲 4 条超窗），四格同窗核对
  窗内4甲对照 —— 同屏 4 窗内 + 4 窗外，排除“一过期就全局停推”
  旁读同值    —— 策略页窗秒与补传窗旁读任何时刻同值
  对读脊      —— 只旁读，不得替代作废裁决
所有状态变更只走 HTTP 真实入口；测试代码无任何 SQL 写操作。
"""
from conftest import assert_arm
from harness import (
    MIX_AGE_SEC,
    MIX_WINDOW_SEC,
    PENDING,
    SENT,
    VOID_MARK,
    analyze_push,
    four_grids,
    make_outside_rows,
    snapshot,
    sleep_for_age,
)

JIA = 1  # 脊端甲
YI = 2   # 脊端乙


def _grid_assertions(grids: dict):
    """四格必须同窗齐抄，缺一不可，禁止单格宣称成立。"""
    assert set(grids) == {
        "device",
        "expired_before_pending",
        "expired_after_pending",
        "push",
        "ack_delta",
    }
    assert grids["push"] is not None


def test_main_bag_fixed_run_order(ridge, capsys):
    rg = ridge

    # ① 策略页抄补传窗秒（只抄，改窗秒是另一个控件，后面单独点）
    w0 = rg.policy()["replay_window_sec"]
    assert isinstance(w0, int)

    # ② 断线签确认甲离线并有待补：先离线，再经入缓条真实入口造待补
    rg.offline(JIA)
    seqs = []
    for i in range(4):  # 窗外半4
        r = rg.ingest(JIA, f"窗外丁-{i + 1}")
        assert r["status"] == PENDING
        seqs.append(r["seq"])
    disc = next(d for d in rg.disconnects() if d["device_id"] == JIA)
    assert disc["online"] == "否" and disc["pending"] == 4
    pending_before_expiry = rg.pending_count(JIA)

    # 把窗秒拧过期（负窗：任何真实库龄都超窗；不碰计时器实现，不手改 at）
    rg.set_window(-60)
    pending_after_expiry = rg.pending_count(JIA)

    # ③ 补传窗抄窗秒旁读与待补条数，须能看出窗外丁已过期
    rep = rg.replay()
    pol = rg.policy()
    assert rep["replay_window_sec"] == pol["replay_window_sec"] == -60  # 两处同值
    rep_keys = sorted((b["device_id"], b["seq"]) for b in rep["pending"])
    assert sorted((JIA, s) for s in seqs) <= rep_keys
    assert len(rep["pending"]) == 4  # 此时只有甲的 4 条待补

    # ④ 入缓条确认窗外丁仍标待补或作废态（推送前不得已发、不得有回执）
    statuses = rg.row_status(JIA)
    for s in seqs:
        assert statuses[s] in (PENDING, VOID_MARK)
        assert statuses[s] != SENT
    assert rg.ack_seqs(JIA).isdisjoint(seqs)

    # ⑤ 点补传推送（与改窗秒不同控件：路由 /补传窗/推送 vs POST /策略页）
    pre = snapshot(rg)
    http = rg.push_raw(JIA)
    push_ok = http.status_code == 200
    push_body = http.json() if push_ok else {"error": http.text}
    post = snapshot(rg)

    # ⑥ 回执核有无新回执（增量，不靠总数猜）
    ack_delta = sorted(post["ack_by_dev"].get(JIA, set()) - pre["ack_by_dev"].get(JIA, set()))
    ack_delta_count = post["ack_total"] - pre["ack_total"]
    assert ack_delta_count == len(ack_delta)

    # ⑦ 水位读与对读脊脊积压差
    assert post["depth"] == pre["depth"] - 4  # 无论作废还是已发，四条都离缓
    vv = rg.verify()
    assert "深度=" in vv["projection"]["projection"]
    # 对读脊只报综合投影，不含逐行超窗裁决字段——它不能替代本夹具的臂裁决
    assert "replay_window_sec" not in vv["projection"]

    # ⑧ 端名册确认甲端身份未漂
    assert rg.device_name(JIA) == "脊端甲"

    grids = four_grids(
        rg, JIA, pending_before_expiry, pending_after_expiry, push_body, ack_delta_count
    )
    _grid_assertions(grids)

    verdict = analyze_push(
        rg, JIA, seqs, [], pre, post, push_ok, push_body.get("sent")
    )
    arm = assert_arm(verdict)
    capsys.readouterr()  # 清缓冲，下面统一打印
    print("\n[主袋四格]", grids)
    print("[主袋裁决] arm =", arm, "| 窗外终态 =", verdict["outside_final"],
          "| 回执增量 =", ack_delta)

    # 行来源证据：只能是离线后经入缓条真实入口造出
    kinds = {(e["kind"], e["detail"]) for e in rg.events()}
    assert any(k == "离线" for k, _ in kinds)
    assert all(any(k == "入缓" and f"seq={s}|待补" in d for k, d in kinds) for s in seqs)


def test_inwindow_control_four_plus_four(ridge, capsys):
    """窗内4甲（未过期）与窗外半4同屏：两臂都必须把窗内 4 条送出。"""
    rg = ridge
    rg.offline(JIA)
    rg.set_window(MIX_WINDOW_SEC)
    old, new = [], []
    for i in range(4):  # 窗外半4：先造，老化到严格超过窗秒
        old.append(rg.ingest(JIA, f"窗外-{i + 1}")["seq"])
    sleep_for_age()
    assert MIX_AGE_SEC > MIX_WINDOW_SEC  # 保证老行严格超窗
    for i in range(4):  # 窗内4甲：窗秒不变，新行龄近似 0，严格窗内
        new.append(rg.ingest(JIA, f"窗内-{i + 1}")["seq"])

    rep = rg.replay()
    assert len(rep["pending"]) == 8 and rep["replay_window_sec"] == MIX_WINDOW_SEC

    pre = snapshot(rg)
    http = rg.push_raw(JIA)
    push_ok = http.status_code == 200
    push_body = http.json() if push_ok else {"error": http.text}
    post = snapshot(rg)
    ack_delta = sorted(post["ack_by_dev"].get(JIA, set()) - pre["ack_by_dev"].get(JIA, set()))

    verdict = analyze_push(rg, JIA, old, new, pre, post, push_ok, push_body.get("sent"))
    arm = assert_arm(verdict)

    # 两臂共同铁律：窗内 4 条必须送出且有回执，不能一过期全局停推
    assert verdict["inwindow_acked"] == sorted(new)
    assert all(verdict["inwindow_final"][s] == SENT for s in new)
    if arm == "keep":
        assert push_body["sent"] == 8 and len(ack_delta) == 8
    else:
        assert push_body["sent"] == 4 and len(ack_delta) == 4
        # 作废侧积压下降后，入缓条不得仍把窗外丁标成可推待补
        assert all(rg.row_status(JIA)[s] == VOID_MARK for s in old)
        assert (JIA, old[0]) not in snapshot(rg)["replay_pending_keys"]

    grids = four_grids(rg, JIA, 8, 8, push_body, len(ack_delta))
    _grid_assertions(grids)
    capsys.readouterr()
    print("\n[对照袋四格]", grids)
    print("[对照袋裁决] arm =", arm, "| 窗外 =", verdict["outside_final"],
          "| 窗内 =", verdict["inwindow_final"])


def test_window_side_read_always_equal(ridge):
    """策略页补传窗秒与补传窗页旁读必须同值，负/大都不能让推送钮失效。"""
    rg = ridge
    for w in (120, -60, 99999):
        rg.set_window(w)
        assert rg.policy()["replay_window_sec"] == w
        assert rg.replay()["replay_window_sec"] == w
        # 推送控件始终可触发（无待补时 sent=0 也算触发成功）
        r = rg.push_raw(JIA)
        assert r.status_code == 200 and "sent" in r.json()


def test_verify_spine_cannot_decide_arm(ridge):
    """对读脊若只报综合投影，不得替代作废裁决：裁决只认行态与回执。"""
    rg = ridge
    rg.offline(JIA)
    seqs = make_outside_rows(rg, JIA, 3, "对读脊旁证", window_sec=-60)
    before = rg.verify()
    pre = snapshot(rg)
    rg.push(JIA)
    post = snapshot(rg)
    after = rg.verify()
    # 对读脊前后都只是文案投影；臂裁决由 analyze_push 基于行态/回执独立得出
    assert set(before["projection"]) == set(after["projection"]) == {"id", "kind", "projection", "at"}
    verdict = analyze_push(rg, JIA, seqs, [], pre, post, True, None)
    assert_arm(verdict)
