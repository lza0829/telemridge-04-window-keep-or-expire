"""
其余各门与横切守卫：
  切端门     —— 乙也有超窗待补时，甲的裁决不得误清乙；条数分格旁读
  半截门     —— 改窗秒改大/改小各一次半截失败，窗外半4不得被误清
  冷加载门   —— 新进程视角重载同一库，窗秒/待补残留/积压结论不漂
  切端门(回切) —— 切到乙再切回甲，甲侧超窗结论不丢
  二次同构门 —— 连续第二套同构夹具，落侧口径不得自己变
  只读骨     —— 背压骨/稀样骨/半缓途本拍只旁读，不插手超窗命运
  控件守卫   —— 策略页/补传窗缺控件即停；改窗秒与推送不是同一控件
"""
from pathlib import Path

from conftest import assert_arm
from harness import (
    PENDING,
    SENT,
    VOID_MARK,
    Ridge,
    analyze_push,
    make_outside_rows,
    snapshot,
)

JIA = 1
YI = 2
FRONTEND = Path(__file__).resolve().parents[1] / "frontend" / "src"


def test_yi_isolation_when_jia_arms(ridge):
    """甲作废不得误清乙：乙的超窗待补必须原样分格保留。"""
    rg = ridge
    rg.offline(JIA)
    rg.offline(YI)
    jia_seqs = make_outside_rows(rg, JIA, 4, "甲窗外", window_sec=-60)
    yi_seqs = make_outside_rows(rg, YI, 3, "乙窗外", window_sec=-60)
    # 分格旁读：甲乙 pending 各自独立计数
    assert rg.pending_count(JIA) == 4 and rg.pending_count(YI) == 3
    assert rg.disc_pending(JIA) == 4 and rg.disc_pending(YI) == 3

    pre = snapshot(rg)
    http = rg.push_raw(JIA)
    post = snapshot(rg)
    verdict = analyze_push(rg, JIA, jia_seqs, [], pre, post,
                           http.status_code == 200,
                           http.json().get("sent") if http.status_code == 200 else None)
    arm = assert_arm(verdict)

    # 乙的三条：行态、待补标记、断线签积压、补传窗清单全部原样
    yi_status = rg.row_status(YI)
    assert all(yi_status[s] == PENDING for s in yi_seqs)
    assert rg.pending_count(YI) == 3 and rg.disc_pending(YI) == 3
    assert rg.ack_seqs(YI) == set()  # 甲推送不得为乙凭空造回执
    rep_keys = set(snapshot(rg)["replay_pending_keys"])
    assert {(YI, s) for s in yi_seqs} <= rep_keys
    assert {(JIA, s) for s in jia_seqs}.isdisjoint(rep_keys)
    # 甲自己那侧仍然完全自洽
    if arm == "void":
        assert all(rg.row_status(JIA)[s] == VOID_MARK for s in jia_seqs)


def _half_fail_once(rg: Ridge, new_window: int, tag: str):
    """半截失败：窗外半4始终不动；改窗秒请求整体回滚，窗秒回到 -60。"""
    rg.offline(JIA)
    seqs = make_outside_rows(rg, JIA, 4, tag, window_sec=-60)
    pre = snapshot(rg)

    # 400：背压模式非法 -> 整个策略事务回滚，连带窗秒也不得生效
    r = rg.set_policy_raw(replay_window_sec=new_window, backpressure="不存在的模式")
    assert r.status_code == 400, r.text
    mid = snapshot(rg)
    assert mid["window_policy"] == mid["window_replay"] == -60
    assert rg.pending_count(JIA) == 4
    assert all(rg.row_status(JIA)[s] == PENDING for s in seqs)

    # 422：类型非法（字符串塞进整数字段）同样必须半截回滚
    r2 = rg.set_policy_raw(replay_window_sec="不是数字")
    assert r2.status_code == 422, r2.text
    post = snapshot(rg)
    assert post["window_policy"] == post["window_replay"] == -60
    # 待补集合逐键比对：半截改窗不得误清任何一条
    assert post["status"] == pre["status"]
    assert post["pending_per_dev"] == pre["pending_per_dev"]
    assert post["replay_pending_keys"] == pre["replay_pending_keys"]
    assert rg.ack_seqs(JIA) == set()
    return seqs


def test_half_fail_grow_and_shrink_window(tmp_path):
    """窗秒旁读改大、改小各试一次半截失败，待补不得被半截改窗误清。

    两个方向各用一套独立库，各自完整裁决，避免行集互相串账。
    """
    for new_window, tag in ((99999, "改大"), (-999999, "改小")):
        rg = Ridge(tmp_path / f"half-{new_window}.db")
        seqs = _half_fail_once(rg, new_window, tag)
        # 回滚后再推送：窗外行仍按正常两臂之一被处理，半截操作没有留下暗账
        pre = snapshot(rg)
        http = rg.push_raw(JIA)
        post = snapshot(rg)
        verdict = analyze_push(
            rg, JIA, seqs, [], pre, post, http.status_code == 200,
            http.json().get("sent") if http.status_code == 200 else None,
        )
        assert_arm(verdict)
        # 半截期间的失败策略不得产生任何回执
        assert all(s not in pre["ack_by_dev"].get(JIA, set()) for s in seqs)


def test_cold_reload_keeps_conclusion(ridge, tmp_path):
    """冷加载门：模拟新进程重新打开同一 db 文件，三读数与落侧不变。"""
    rg = ridge
    rg.offline(JIA)
    seqs = make_outside_rows(rg, JIA, 4, "冷加载", window_sec=-60)
    pre = snapshot(rg)

    # 推送后落定，再用“第二个进程视角”重开同一文件
    push_http = rg.push_raw(JIA)
    push_body = push_http.json()
    settled = snapshot(rg)

    rg2 = Ridge(tmp_path / "ridge.db")
    cold = snapshot(rg2)
    assert cold["window_policy"] == cold["window_replay"] == settled["window_policy"]
    assert cold["status"] == settled["status"]
    assert cold["pending_per_dev"] == settled["pending_per_dev"]
    assert cold["disc_pending"] == settled["disc_pending"]
    assert cold["depth"] == settled["depth"]
    assert cold["ack_by_dev"] == settled["ack_by_dev"]
    assert rg2.device_name(JIA) == "脊端甲"

    # 冷态下重新独立裁决一次，结论必须站得住
    verdict = analyze_push(rg2, JIA, seqs, [], pre, cold, True, push_body.get("sent"))
    arm1 = assert_arm(verdict)
    # 再冷开一次，连续结论不漂
    rg3 = Ridge(tmp_path / "ridge.db")
    verdict2 = analyze_push(rg3, JIA, seqs, [], pre, snapshot(rg3), True, push_body.get("sent"))
    assert verdict2["arm"] == arm1


def test_switch_device_and_back(ridge):
    """切到乙再切回甲，甲侧超窗结论不得丢。"""
    rg = ridge
    rg.offline(JIA)
    jia = make_outside_rows(rg, JIA, 4, "甲回切", window_sec=-60)
    rg.offline(YI)
    yi = make_outside_rows(rg, YI, 2, "乙旁观", window_sec=-60)

    # “切到乙”：只对乙读数/操作，不动甲
    assert rg.pending_count(YI) == 2
    assert all(rg.row_status(YI)[s] == PENDING for s in yi)
    # “切回甲”：甲的窗外行原样还在
    assert rg.pending_count(JIA) == 4
    assert all(rg.row_status(JIA)[s] == PENDING for s in jia)
    assert rg.replay()["replay_window_sec"] == -60

    pre = snapshot(rg)
    http = rg.push_raw(JIA)
    post = snapshot(rg)
    verdict = analyze_push(rg, JIA, jia, [], pre, post, http.status_code == 200,
                           http.json().get("sent") if http.status_code == 200 else None)
    assert_arm(verdict)
    # 乙继续不受影响
    assert rg.pending_count(YI) == 2 and rg.ack_seqs(YI) == set()


def test_second_identical_fixture_same_arm(ridge, tmp_path):
    """连续第二次同构超窗夹具，口径不得自己变。"""
    def build_and_push(db_file):
        r = Ridge(db_file)
        r.offline(JIA)
        seqs = make_outside_rows(r, JIA, 4, "同构", window_sec=-60)
        pre = snapshot(r)
        http = r.push_raw(JIA)
        post = snapshot(r)
        v = analyze_push(r, JIA, seqs, [], pre, post, http.status_code == 200,
                         http.json().get("sent") if http.status_code == 200 else None)
        return v

    v1 = build_and_push(tmp_path / "one.db")
    v2 = build_and_push(tmp_path / "two.db")
    assert v1["problems"] == [] and v2["problems"] == []
    assert v1["arm"] == v2["arm"]
    # 两套库的窗外终态形态一致
    assert sorted(v1["outside_final"].values()) == sorted(v2["outside_final"].values())


def test_readonly_bones_must_not_touch_expiry(ridge):
    """背压骨、稀样骨、半缓途本拍只旁读，不得插手超窗命运。"""
    rg = ridge
    rg.offline(JIA)
    seqs = make_outside_rows(rg, JIA, 4, "只读骨", window_sec=-60)
    pre = snapshot(rg)

    # 只读口被调用若干次
    _ = rg.backpressure()
    _ = rg.downsample()
    half = rg.half_start(YI, "半缓途本拍")  # 落在乙，且不收口
    assert half["half_id"] >= 1
    _ = rg.half_list()

    post = snapshot(rg)
    assert post["status"] == pre["status"]
    assert post["window_policy"] == pre["window_policy"] == -60
    assert post["pending_per_dev"] == pre["pending_per_dev"]
    assert all(rg.row_status(JIA)[s] == PENDING for s in seqs)
    assert rg.ack_seqs(JIA) == set()
    # 半缓途那条在途行没有收口，绝不进入甲的缓冲账
    assert rg.pending_count(JIA) == 4


def test_frontend_controls_present_and_distinct():
    """策略页或补传窗缺控件则先停；改窗秒与点推送不得是同一控件。"""
    policy_vue = (FRONTEND / "views" / "Policy.vue").read_text(encoding="utf-8")
    replay_vue = (FRONTEND / "views" / "Replay.vue").read_text(encoding="utf-8")

    assert "replay_window_sec" in policy_vue, "策略页缺少补传窗秒控件"
    assert "/策略页" in policy_vue, "策略页缺少保存路由"
    assert "replay_window_sec" in replay_vue, "补传窗缺少窗秒旁读"
    assert "/补传窗/推送" in replay_vue, "补传窗缺少推送控件"
    # 推送控件不得出现在策略页；补传窗页对窗秒只读展示，不得把窗秒做成可编辑输入
    assert "/补传窗/推送" not in policy_vue
    assert 'v-model.number="form.replay_window_sec"' not in replay_vue
    assert 'v-model' not in replay_vue or 'v-model.number="deviceId"' in replay_vue


def test_negative_and_huge_window_push_button_still_fires(ridge):
    """保留侧语义底线：即使窗秒旁读为负或过大，推送钮仍须可触发且能送出待补。"""
    rg = ridge
    for w, tag in ((-1, "负窗"), (10 ** 9, "巨窗")):
        rg.offline(JIA)
        seqs = make_outside_rows(rg, JIA, 2, tag, window_sec=w)
        pre = snapshot(rg)
        http = rg.push_raw(JIA)
        assert http.status_code == 200, f"{tag} 下推送钮无法触发"
        body = http.json()
        assert body["sent"] >= 1
        post = snapshot(rg)
        verdict = analyze_push(rg, JIA, seqs, [], pre, post, True, body.get("sent"))
        # 不预设臂，但无论哪侧都不允许错账；负/巨窗本身不得让按钮失效
        assert verdict["problems"] == []
