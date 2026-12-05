# tb_f01 / tannbark-01 处置记录 · 「浸灰钟点未满禁投鞣剂开鼓」

> 接班工段长交接口径。主链路编号 `tannbark-01`，争用键「浸灰投剂卡」。
> 工号口令（`tanner/bark-demo`、`viewer/bark-demo`）与成革库卷
> （`BIN-A-01/02`、`BIN-B-01`）按现网不动，由 `tests/tb_f01_lime_clock.py`
> `test_worker_credentials_and_bin_ledger_unchanged` 断言钉死。

## 一、落库正确性口径（取舍段，择一写死，禁止两路并用）

**本任务择【甲路径 A】，代码常量 `backend/policy.py: LIME_CLOCK_GATE_PATH = "A"`、
`backend/lime_flow.py: CORRECTNESS_PATH = "A"`。**

- **甲路径（采用）**：浸灰钟点核验与正式开鼓投剂写入捆进**同一个 SQLite 事务**
  （`backend/tan_batch_flow.py: open_batch` 内 `try/except + commit/rollback`）：
  写 `tan_batches` 正式开鼓行 → `lime_dose_cards` 升正并写同窗投剂戳 →
  `lime_cards` 置「已投剂开鼓」→ `tann_vats` 置「鞣制中」，一次提交。
  钟点未满在任何正式写入前抛 `policy.RuleError`；写入中途失败整体回滚。
  **失败则正式区不增行**——`tests/tb_f01_lime_clock.py` 对表计数、
  批次号、投剂卡状态/`batch_id`/戳、回滚边界逐项可断言
  （含 `test_path_a_midwrite_failure_rolls_back_formal_rows` 注入中途故障）。
- **乙路径（不采用）**：先写影子投剂匣、正式开鼓栏保持原样、随后服务端原子迁入。
  本实现**没有** shadow 表、**没有**迁入任务；
  `test_no_path_b_shadow_tables_exist` 与 `test_path_choice_is_fixed_to_a_and_b_not_present`
  对乙路径做反向钉死。
- 说明：`lime_dose_cards`（浸灰投剂卡）是争用键实体与作业凭证，投剂前为「待投剂」，
  其升正与正式开鼓**同事务**完成，不是乙路径的影子匣。

**同窗**：一次开鼓只取一个窗口时刻 `window`，钟点快照 `clock_at` 与投剂戳
`dose_at` 写入同一 ISO 时间戳（测试断言二者相等且等于注入钟面）。

## 二、三面假绿分治（禁止单点救齐三红）

| 面 | 测试文件 | 缺陷现象 | 处置（各自独立） |
|---|---|---|---|
| 甲·钟点/落库边界 | `tests/tb_f01_lime_clock.py`（12 项） | 钟点未满仍增正式开鼓行 | 新增 `backend/lime_flow.py` 浸灰计时服务；`tan_batch_flow.open_batch` 联改第二闸；甲路径同事务 |
| 乙·页面假绿 | `tests/tb_f01_mirage_dose.py`（17 项） | 鞣槽页把未满刷成「可投」假绿 | 新增 `frontend/js/views/lime.js` 浸灰页；重写 `frontend/js/views/batches.js` 鞣槽页闸口面板；`dashboard.js` 只读看板；状态只认服务端 `can_dose/clock_full` |
| 争用·双成 | `tests/tb_f01_race_lime.py`（3 项） | 同一浸灰投剂卡并发双请求双成 | `backend/mutex.py` 增 `LockContended`（HTTP 409）；请求级唯一 holder 令牌 + 投剂卡 CAS 升正；`race_tb_f01_lime.py` 双请求脚本 |

两扇闸口必须同时存在（已联改两端）：
1. 浸灰计时服务 `lime_flow.evaluate_gate/assert_clock_full`；
2. 鞣制开鼓服务 `tan_batch_flow.open_batch` 在写正式行前调用同一闸口——
   经典 `POST /api/tan/batches`（带 `lime_card_id`）同样被拦
   （`test_tan_drum_service_own_gate_blocks_underclock_lime`、
   `test_legacy_tan_batch_http_route_enforces_lime_gate`）。

**总览不得代签开鼓**：`/api/lime/overview` 恒返回 `proxy_signoff=false`；
`app.routes` 中无任何 `/dashboard` 的 POST 路由；
`POST /api/dashboard/lime/.../sign-drum` 返回 404；总览页无开鼓写调用。

## 三、TDD 顺序与红灯证据

1. 先建夹具 `fixtures/tb_f01_lime_incident.json`
   （场景「浸灰未满却投鞣剂开鼓」：规定 24h、3h 前起算）与三个测试文件、
   `pytest.ini` 增加 `python_files = ... tb_f01_*.py`。
2. **先红**：`pytest tests/tb_f01_lime_clock.py tests/tb_f01_mirage_dose.py tests/tb_f01_race_lime.py`
   → 3 个文件 collection error（`ModuleNotFoundError: backend.lime_flow / backend.lime_fixture`），
   exit code 2。
3. 用夹具对**改前旧码**复现事故（一次性取证脚本）：旧 `tan_batch_flow.open_batch`
   无浸灰钟概念，调用后 `tan_batches` 由 2 行增至 3 行，
   `TAN-TB01-ILLEGAL`（status=鞣制中）落库——「钟点未满仍增正式开鼓行」事故成立。
4. 见红后才改实现（后端服务/存储/锁/策略/路由 → 前端五页 → 竞态脚本）。
5. **转绿**：三个文件 32 项全过；全量 `pytest -q` **38 passed**（含母仓冒烟 6 项，无回归）。

## 四、核验记录（真实起栈 + 页序）

- `python race_tb_f01_lime.py --mode both`：服务层与 HTTP 双请求均
  `成功=1 拒绝=1 正式开鼓行=1 投剂卡状态=已投剂开鼓`，退出码 0；
  HTTP 败者得 `409` 且错误含「浸灰投剂卡」。
- `/tmp/tb01_e2e_pages.py` 对真实 uvicorn 按
  **登录页 → 浸灰页（起手）→ 鞣槽页 → 总览页 → 库位页** 走查：
  **33 PASS / 0 FAIL**（含未满 400 零增行、同窗戳相等、viewer 401、
  第二闸拦经典开鼓、总览代签 404、库位三码不变、工号口令不变）。
- `node --check` 六个 JS 文件通过；`@vue/compiler-dom` 编译
  lime/batches/dashboard/app 四个模板均 0 错误。
- 按 README 原端口 `13240` 起服务冒烟：事故卡
  `('LDOSE-TB01-JIA', clock_full=False, can_dose=False, '浸灰未满·禁投')`，
  投剂请求 `HTTP 400` + 统一未满文案。
- 并发加固：`POST /api/lime/dose-cards/{code}/start` 改用 **per-request
  SQLite 连接**（鉴权仍走全局连接），消除单例连接跨线程交错的抖动；
  加固后 HTTP 竞态单测连跑 8 次、全量 `pytest` 连跑 5 次均 38 passed，
  `race_tb_f01_lime.py --mode http` 连跑 3 次退出码均 0。
- 两套解释器均可复现：`.venv/bin/pytest`（Python 3.11 venv）与
  系统 `python3 -m pytest`（依赖已按 requirements 装入用户站点）下，
  指定三文件均 **32 passed**。

## 五、新增/改动清单

- 新增：`backend/lime_flow.py`（浸灰计时服务/甲路径用例）、
  `backend/lime_fixture.py`（夹具装载+CLI）、
  `fixtures/tb_f01_lime_incident.json`、
  `frontend/js/views/lime.js`（浸灰页）、
  `race_tb_f01_lime.py`（并发双请求脚本）、
  `tests/tb_f01_lime_clock.py`、`tests/tb_f01_mirage_dose.py`、`tests/tb_f01_race_lime.py`、
  本记录。
- 联改：`backend/policy.py`（口径常量+统一文案）、`backend/store.py`
  （`lime_cards`/`lime_dose_cards` 表、`tan_batches.lime_card_id` 迁移、种子显式列、统计）、
  `backend/mutex.py`（`LockContended`）、`backend/tan_batch_flow.py`
  （开鼓第二闸+同事务升正+回滚）、`app.py`（lime 路由/409/不变量）、
  `frontend/js/api.js`、`frontend/js/app.js`、`frontend/index.html`、
  `frontend/js/views/batches.js`、`frontend/js/views/dashboard.js`、
  `frontend/css/tannbark.css`、`pytest.ini`。
- 未动：`fixtures/seed.json`、`backend/identity.py`、用户口令、`leather_bins` 库卷数据；
  母仓既有流程与 `tests/test_smoke.py` 保持通过。
- 运行环境：系统 Python 无 fastapi/pytest，已建 `/workspace/.venv` 并按
  `requirements.txt` 安装；测试命令用 `.venv/bin/python -m pytest`。
