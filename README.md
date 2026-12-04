# 社区天文馆触读星图讲解台

编辑导入当晚观测，选择星点和视窗。审阅员核对校样及每针出处并批准。值班员开场定台，讲师换入获准星图或以现场标记指示星位。换图回包丢失后，值班员按原单继续办理或核回。讲解结束时封存实际换图记录，下一班按交班号读取。

## 运行

使用 Python 3.11 标准库。项目根目录下，平台提供的正常回归入口是 `python3 -B check_project.py`。也可用 `python3 -B -m unittest discover` 发现完整套件。`python3 -B demo.py` 在临时目录创建两套库，启动环回服务并执行从校样到失答核回和关场的样例。正常回归和演示退出时清理各自的临时目录。

持久运行时，在两个终端使用各自可写的 SQLite 路径。初始化可在原路径重复执行并继续使用既有数据。

```sh
python3 -B -m board.http --db /path/to/data/board.db --port 8171
python3 -B -m release.http --db /path/to/data/release.db --board-port 8171 --port 8170
```

公开 API 在 `127.0.0.1:8170`。台端环回 API 由发布服务调用。使用 UTF-8 JSON 对象提交 POST。路径中的标识应作 URL 百分号编码。请求标识由调用者提供，使用非空可打印字符串，最多 128 字符，首尾无空白。

## 制稿

| 方法与路径 | 请求字段 | 成功结果 |
| --- | --- | --- |
| `POST /observations` | `observation_id`, `points`。每点含 `point_id`, `row`, `column`, `source` | 完整固定观测版，包含 `version` 和 `revision` |
| `GET /observations/{version}` | 固定版号 | 该版星点和出处 |
| `POST /drafts` | `draft_id`, `observation_version`, `point_ids`, `viewport` | 当前草稿修订、选点、视窗、`pins` 和 `sources` |
| `GET /drafts/{draft_id}` | 草稿号 | 当前修订和校样 |
| `POST /approvals` | `draft_id`, `request_id` | `approval_id` 等于批准请求号，另含 `draft_revision`、底图针位及出处 |
| `GET /approvals/{approval_id}` | 批准号 | 原批准快照 |

固定源网格是 8×8 逻辑格，坐标从 0 开始。整数坐标处于 `[0,8)`。观测整件校验后才追加版本，版本形如 `night:1`。视窗由 `top`, `left`, `rows`, `columns` 指定，正整数跨度须让整个视窗留在源网格内。半开裁剪后，以视窗起点为原点，每 2×2 源格对应一针，针行列由相对行列分别除以 2 向下取整。针位按行列升序唯一，同针出处按点号稳定排列。`sources` 的每项含 `pin` 与 `points`，后者保留观测版、点号、原始行列与来源。空选择和完全裁剪均产出可批准的空底图。坏校样请求保持当前修订。同批准号同草稿可复领原件，批准后编辑同一草稿只产生新草稿修订。

## 讲解与交班

| 方法与路径 | 请求字段 | 成功结果 |
| --- | --- | --- |
| `POST /sessions` | `session_id`, `station_id`, `rows`, `columns` | 开放场次与固定台网格 |
| `POST /changes` | `station_id`, `approval_id`, `request_id` | 实显首执或原首执 |
| `POST /markers` | `station_id`, `marker_id`, `pins` | 本次标记操作后的当前显示 |
| `GET /stations/{station_id}` | 台号 | `session_id`, `approval_id`, `sequence` 和当前 `pins` |
| `GET /changes/{request_id}` | 原换图号 | 查回固定的实显首执，尚未查实返回 202 |
| `POST /sessions/close` | `session_id`, `handover_id` | 固定交班件，仍有待查单时返回 202 |
| `GET /handovers/{handover_id}` | 交班号 | 已封存交班件和按实显序号排列的 `receipts` |

换图接单固定台号、场次和批准件。实际换图在台端安装获准底图，与该时点的现场标记取并集。每枚针只要有底图或一项标记支持就凸起。全量替换某标记或提交空数组仅影响该标记号。现场针坐标仍为整数，按台面网格校验。台面从空底图开始，其换图序号沿台号递增。标记提交和复领均保持实显序号。

首执含 `request_id`, `station_id`, `session_id`, `approval_id`, `origin`, `sequence`, `pins`。`origin` 含原草稿号、批准的草稿修订及观测版号，该批准件可供查阅逐针出处。`pins` 是实际换图提交后的完整针面。已实显但失答的请求经查询或原参重投核回首执。尚未实显的原单可同号同参继续办理。标记可在送达或回包等待期间照常办理。已成立原单的复领保持当前台面和历史原执。

同台同一时刻只开放一场。关场依本场待查单裁决。无待查单后，关场申请建立接单屏障，台端以一笔事务保存交班和关闭状态。屏障建立后的台端失联可按同一场次和交班号恢复。关场后可以继续查询当前台面、领取历史原执或交班件。后续场次从空底图、空标记开始，保留台号实显序号和历史记录。

成功为 200。非法数据为 400，未知资源为 404，原号异参、重复开场与关场后现场写入为 409。换图已接单但未查实为 202，含 `status: pending` 和 `request_id`。关场尚不能确认时为 202，含 `session_id` 和 `unresolved`。尚未建立接单事实时台端不可用为 503。

## 样例与回归

`samples/night.json` 是固定观测上游。示例视窗从 `(0,0)` 开始且跨度 2×2，`a` 和 `a-near` 一起落入 `(0,0)`，列 2 的 `b` 被裁剪。演示以两笔真实环回换图保留原稿出处，第一笔实显后丢失回包，第二笔先获确认。结清后交班依台端序号仍为第一笔、第二笔。

`tests/test_preparation.py` 核对整件接纳、旧观测版、裁剪、同针出处、空校样及重开。`tests/test_show.py` 核对固定批准、标记归属、提交时合成、原号身份与两个失答窗口。`tests/test_handover.py` 核对关场的待查屏障、实际顺序、重开复领和后续场次。夹具通过环回中继暂停送达或扣留台端已提交的 HTTP 回包，业务路径使用真实服务和独立 SQLite 文件。
