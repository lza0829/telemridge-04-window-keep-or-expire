# 超窗待补验收夹具

验证「补传窗秒过期后，断线待补的命运只能落在互斥的一侧」。夹具不预设产品选哪侧，
而是推送后用**行终态 + 回执增量 + 断线积压 + 水位深度**四组事实裁决出实际落侧，
再只套用该侧的全套不变量；任何混合态直接判 `inconsistent`（错账）变红。

## 两侧互斥口径

| 事实 | 保留侧 keep | 作废侧 void |
| --- | --- | --- |
| 窗外行终态 | 全部 `已发` | 全部 `作废`，且从补传窗待补清单消失 |
| 窗外行回执 | 每条都有新成功回执 | **不得**凭空产生任何成功回执 |
| 推送后待补残留 | 0（都送出去了） | 0（都明确作废，不是物理删除） |
| 断线签积压 | 与实际待补条数对得上 | 下降后能对上作废后数字 |
| 同屏窗内行 | 必须正常送出 | 必须正常送出（排除一过期全局停推） |

混合态（既出回执又残留 / 标作废却造回执 / 物理删除不留作废态 / 跨端误清 / 全局停推）一律红。

## 怎么跑

```bash
python3 -m venv .venv
.venv/bin/pip install -r ../backend/requirements.txt httpx pytest
.venv/bin/python -m pytest . -q                      # 12 项验收（默认排除变异）
.venv/bin/python -m pytest . -m mutation -q          # 6 项变异：证明夹具会咬人
TELEMRIDGE_EXPIRY_ARM=void .venv/bin/python -m pytest . -q   # 拍板后钉死某侧
```

`TELEMRIDGE_EXPIRY_ARM=keep|void` 钉死后，产品若落另一侧即红；默认 `adaptive` 只判互斥。

## 文件

- `harness.py`：共享测试台。全部状态变更只走真实 HTTP 路由，**零 SQL 写、不手改
  `buffer_rows.at`**；窗外行只能经「端名册离线 → 入缓条真实入口 → 策略页把窗秒拧过期」造出。
- `conftest.py`：独立 sqlite 库 fixture（每用例一套）、钉死开关、统一裁决入口。
- `test_expiry_fixture.py`：主袋（固定八步开跑顺序、窗外半4、四格同窗）、窗内4甲对照袋、
  窗秒旁读同值、对读脊不得替代裁决。
- `test_expiry_gates.py`：切端隔离（甲不误清乙、分格旁读）、半截改窗失败×2、冷加载、
  切回、二次同构、只读骨、前端控件守卫、负/巨窗推送钮。
- `test_arm_mutation.py`（`mutation` 标记）：正确作废侧实现应放行，四种错账实现必须红。

## 五门与题面约束落点

| 门/约束 | 用例 |
| --- | --- |
| 主袋 | `test_main_bag_fixed_run_order`（八步顺序 + 四格同窗） |
| 窗内4甲 | `test_inwindow_control_four_plus_four` |
| 窗外半4 | 各 `make_outside_rows(..., n=4)` |
| 冷加载 | `test_cold_reload_keeps_conclusion` |
| 切端 | `test_switch_device_and_back`、`test_yi_isolation_when_jia_arms` |
| 半截失败（改大/改小） | `test_half_fail_grow_and_shrink_window` |
| 只读骨不插手 | `test_readonly_bones_must_not_touch_expiry` |
| 控件分离 | `test_frontend_controls_present_and_distinct` |

夹具刻意不规定计时器与过期扫描怎么实现；负窗/小窗老化只是旁读输入。急抛、上线清待补、
硬水位挤旧不纳入本次超窗分叉，相关产品代码未改。
