# 槐桥社区电影资料馆单轨审听服务

编辑登记口述音轨并冻结剪辑。审听员可分班领听，停听时按接收端确认的前缀留执。发行员看到整稿听齐后可签发，放映员凭件号取回签发时的音样、出处和首执引用。

需要 Python 3.11，无需安装依赖。在项目根目录运行：

```sh
python3 -B -m delivery init --db ./archive.sqlite3
python3 -B -m delivery serve --db ./archive.sqlite3 --port 8765
```

`init` 只补入缺失的样例号 A、E，两者均为 8000 Hz 和 `[2,4,6,8]`，各自保有原录身份。`serve` 绑定 `127.0.0.1`，同一数据库可重开。试听的接收边界是本机逐拍接收端。HTTP 响应在首执提交后返回，重领已提交的首执不会再次送样。

## HTTP 接口

POST 请求体为 JSON 对象。原帧和稿拍从 0 开始，区间左闭右开。采样率使用正整数 Hz，PCM 为非空整数数组。录次号和请求号为非空 UTF-8 文本。URL 中的请求号按单一路径段进行百分号编码。稿号和件号由服务分配，为正整数。

| 请求 | 请求体示例 | 成功响应 |
| --- | --- | --- |
| `POST /recordings` | `{"recording_id":"B","sample_rate":8000,"samples":[6,4,10]}` | 200，`recording_id`、`sample_rate`、`frame_count`、`range` |
| `POST /drafts` | `{"cuts":[{"recording_id":"A","start":1,"end":4}]}` | 201，`draft_id`、`sample_rate`、`range`、`samples`、`origins` |
| `POST /listens` | `{"draft_id":1,"request_id":"q1","start":0,"end":3}` | 200，`receipt_id`、`draft_id`、`requested`、`delivered`、`samples` |
| `GET /listens/q1` |  | 200，同一首执 |
| `GET /drafts/1/coverage` |  | 200，`draft_id`、`reviewed`、`missing` |
| `POST /releases` | `{"draft_id":1}` | 201，`release_id`、`draft_id`、`sample_rate`、`samples`、`origins`、`receipt_ids` |
| `GET /releases/1` |  | 200，按原件号读取同一签件 |

多段剪辑按输入顺序拼接，要求采样率相同。`origins` 按稿拍排列，每项含 `beat`、`recording_id` 和 `frame`。A 的 `[1,4)` 得到 `[4,6,8]`，稿拍 0 的原帧号为 1。首执以请求号复领。若本机接收端只确认两拍，则实送 `[0,2)`，覆盖查询报告欠听 `[2,3)`。若接收端首拍即停，实送左右端相等。补听使用新请求号。同号同内容录音登记和同号同参试听均可重领。资格只计固定稿自己的实送首执，整稿听齐时从稿首依次取可推进最远的首执，同终点按请求号顺序取用。签件固定上述依据，新稿另计听证。

JSON 错误响应含 `error`。无效载荷、原帧窗、稿拍窗或混用采样率返回 400。未知原录、稿号、首执或发行件返回 404。录次内容冲突和试听同号改参返回 409。欠听拒签返回 409 和 `missing`，且不产生发行件。

## 回归与演示

```sh
python3 -B check_project.py
python3 -B -m delivery demo
```

`check_project.py` 由运行平台物化。演示创建自己的临时库，通过真实 HTTP 登记补录、冻稿、短送、拒签、补送、签发及同库重开。它检查固定 `[4,6,8]`、准确欠听以及原件复领后输出业务场景。回归还独立校验无效输入、等值异源、初始化保全、零实送、同号并发重试、覆盖归并和签件依据。
