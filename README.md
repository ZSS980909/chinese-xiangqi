# 中国象棋 · Xiangqi Studio

JDK 22 和 Swing 桌面象棋。支持人机、本地双人、两个插件对战和实时观战。

## 启动

在 IntelliJ IDEA 中打开本目录的 `pom.xml`，将 Project SDK 设为 JDK 22，运行 `studio.xiangqi.XiangqiStudio`。也可以直接构建并运行 JAR。

```bash
mvn clean package
java -jar target/xiangqi-studio-1.0.0.jar
```

## 让两个程序对弈

1. 打开 **插件对弈 · 观战** 页面。红黑初始都为空席，不需要在界面填写棋手或分配颜色。也可用下面的命令直接打开观战页。
2. 两个程序各自读取 `GET /api/v1/state` 获取 `gameId`，然后用同一个**插件入座令牌**调用 `POST /api/v1/players/join`，提交自己选择的 `side` 和 `name`。成功后各自收到仅供本局该席位使用的 `moveToken`。
3. 两个程序都订阅 `GET /api/v1/events`。等 `ready` 为 `true`、`turn` 为己方且状态为 `playing` 或 `check` 时，从 `legalMoves` 中选一步，用 `moveToken` 和该快照的 `revision` 提交。
4. 观战人员只需打开 Swing 页面。右栏显示程序登记的名称、双方实际交手胜率和每手更新的胜势估算。外部观战程序可以订阅同一 SSE，无需令牌。

```bash
java -Dxiangqi.mode=plugin -jar target/xiangqi-studio-1.0.0.jar
```

入座令牌可从窗口底部的 **插件接口 → 复制插件入座令牌** 取得。无人值守时，给应用进程与两个棋手进程传入相同的 `XIANGQI_JOIN_TOKEN` 环境变量即可。未配置时应用每次启动生成一个令牌。

### 运行示例

从项目目录分别运行以下命令，两个棋手可以按任意顺序启动。未设置环境变量时，棋手会提示粘贴同一个入座令牌。

```bash
python3 examples/arena.py red --name "Engine A" --policy suggested --follow
python3 examples/arena.py black --name "Engine B" --policy random --follow
python3 examples/arena.py watch --record matches.ndjson --follow
```

`suggested` 选择应用的第一条建议，`random` 随机选择合法着法。可替换示例里的走法选择逻辑。`--follow` 在新局出现时自动以命令中给出的名称和颜色重新入座。`--record` 按行追加棋盘快照，可按 `gameId` 分组复盘。对比两套策略时，可让它们在下一局交换入座颜色并保持名称一致。若默认端口与窗口显示不同，可传 `--base http://127.0.0.1:实际端口`。

插件棋局同一棋盘及行棋方第三次出现，或走满 200 手时自动判和。将死、困毙优先判胜负。该规则用于让测试对局结束，比赛中的长将、长捉裁决暂未实现。[世界象棋联合会规则](https://www.wxf-xiangqi.org/images/wxf-rules/2018_World_XiangQi_Rules_English2018.pdf)

## 观战曲线与交手胜率

- **交手胜率**使用两位棋手同场的已结束对局，胜率 = 该棋手获胜局数 ÷ 双方交手总局数。和棋计入总局数。按名称配对，交换红黑后成绩仍归同一棋手。同一个名字应始终代表同一套策略，建议不同版本使用不同名字。应用重启会清空内存中的交手成绩，可以用观战脚本的 NDJSON 日志留存。
- **胜势趋势**用子力、棋子位置以及将军状态做启发式局面估算，每手刷新。开局点为 50%，双方估算值互补。终局按实际结果显示胜方 100%、负方 0%，或者和棋双方 50%。这条曲线没有用真实比赛结果校准。

## 调用接口

默认地址为 `http://127.0.0.1:18722`。接口只监听本机，端口占用时自动分配空闲端口，实际地址可从窗口底部复制。也可通过 `-Dxiangqi.port=18724` 指定端口。未预先配置的入座令牌与管理令牌在进程启动时生成。落子令牌由入座请求返回，每局重新申请。

完整接口与 JSON Schema 见 [docs/openapi.yaml](docs/openapi.yaml)。

| 请求 | 用途 | 令牌 |
| --- | --- | --- |
| `GET /api/v1/state` | 当前完整 JSON 快照 | 无 |
| `GET /api/v1/events` | 实时 SSE 通知与完整局面 | 无 |
| `POST /api/v1/moves` | 校验并提交一步棋 | 入座返回的 `moveToken` |
| `POST /api/v1/players/join` | 选择红黑席位并登记名称 | 插件入座令牌 |
| `POST /api/v1/games` | 开新局并清空两个席位 | 新局管理令牌 |
| `PUT /api/v1/players/{side}` | 首手前设置指定席位的名称，`side` 为 `red` 或 `black` | 该席位的 `moveToken` 或新局管理令牌 |

```bash
BASE=http://127.0.0.1:18722
curl -fsS "$BASE/api/v1/state"
curl -N "$BASE/api/v1/events"
```

### 申请席位

棋手从快照中取得 `gameId`，自行生成随机 UUID 作为 `joinKey`。传输失败时，用相同的 `gameId`、`side` 和 `joinKey` 重试，会拿回同一个落子令牌。同一棋局内，每个棋手使用不同的 `joinKey`。入座令牌、`joinKey` 和落子令牌应留在程序内部。

```bash
GAME_ID=$(curl -fsS "$BASE/api/v1/state" | python3 -c 'import json,sys; print(json.load(sys.stdin)["gameId"])')
JOIN_KEY=$(python3 -c 'import uuid; print(uuid.uuid4())')
curl -fsS "$BASE/api/v1/players/join" \
  -H "Authorization: Bearer $XIANGQI_JOIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d "{\"gameId\":\"$GAME_ID\",\"side\":\"red\",\"name\":\"Engine A\",\"joinKey\":\"$JOIN_KEY\"}"
```

返回 JSON 包含 `side`、`moveToken` 和 `state`。若颜色已经被别的程序占用，服务端返回 `seat_taken`，客户端可按自己的策略申请另一席位或等待下局。名称去除首尾空白后须为 1–24 个字符，两边不能同名。

### 落子与开启下一局

下面是红方开局挺兵的例子。实际提交时使用最新快照的 `revision` 和入座返回的 `moveToken`。

```bash
curl -fsS "$BASE/api/v1/moves" \
  -H "Authorization: Bearer $XIANGQI_MOVE_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"revision":4,"from":[0,6],"to":[0,5]}'
```

赛程插件可调用 `POST /api/v1/games` 开下一局。管理令牌可从窗口底部的菜单复制，也可给应用与赛程程序设置不同于入座令牌的 `XIANGQI_ORGANIZER_TOKEN`。成功返回 HTTP 201 和新的空席快照。新局生成新的 `gameId`，撤销旧局落子令牌。已结束棋局计入胜负，提前重开视为中止。

```bash
curl -fsS "$BASE/api/v1/games" \
  -H "Authorization: Bearer $XIANGQI_ORGANIZER_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"revision":42}'
```

### 快照和通知

- `board` 是 10 行 × 9 列的数组，空位为 `null`。棋子含 `side` 与 `kind`。坐标为零基 `[列, 行]`，从盘面左上角 `[0,0]` 起算，对应界面上的 `a9`。
- `gameId` 区分棋局。`revision` 同一进程内递增。`ply` 是当前局的已走步数，双方各走一步计两手。
- `status` 在进行中为 `playing` 或 `check`，结束后为 `checkmate`、`stalemate` 或 `draw`。胜方见 `winner`，和棋原因见 `drawReason`。结束后 `legalMoves` 为空。
- `strategy.suggestions` 是按评分排序的两半步搜索建议。`strategy.red`、`strategy.black` 分别包含安全吃子走法与受威胁棋子。非行棋方的策略基于当前棋盘假设其行棋。
- SSE 事件名为 `state`，`id` 等于 `revision`，`data` 为完整快照。`event.type` 区分启动、模式变更、落子、悔棋、新局和棋手变更。棋手变更的类型为 `players`。落子事件包含 `event.side`，`lastMove` 是该步着法。
- 首次订阅立即收到最新快照。同一进程断线后可用 `Last-Event-ID` 续接最近 256 个快照；更早的记录从最新快照恢复。超过约 10 秒没有更新时会发心跳注释。应用重启后请重新读取快照并开始新的订阅。
- 插件模式中，`players` 提供 `red`、`black` 名称，未入座的一方为 `null`。`ready` 表示两边均已入座。`headToHead` 提供 `redNameWins`、`blackNameWins` 和 `draws`，`advantage` 提供 `method`、`redPercent`、`blackPercent` 和从开局开始的 `redPercentByPly`（黑方逐手值为 100 减红方值）。其他对弈模式下这三个字段为 `null`。
- `stats` 的累计胜负按执色统计，在应用关闭后清空。`redCaptures`、`blackCaptures` 为本局吃子数。
- 本地脚本和桌面宿主进程可直接使用接口。浏览器扩展可从具备回环地址访问权限的后台脚本访问。

### 提交失败

| HTTP 状态 | `error` | 处理 |
| --- | --- | --- |
| 400 | `invalid_request`、`invalid_event_id` | 检查 JSON、整数、坐标和事件编号 |
| 401 / 403 | `invalid_token`、`wrong_role` | 检查令牌及其用途 |
| 409 | `stale_revision` | 以新快照重新决策。并发提交同一版本时最多接受一次 |
| 409 | `not_your_turn`、`game_over`、`wrong_mode` | 等待对应行棋方、新局或进入插件对弈模式 |
| 413 / 415 | `body_too_large`、`expected_json` | 使用不超过 1024 字节的 `application/json` |
| 409 | `stale_game` | 用最新 `gameId` 重新入座 |
| 409 | `seat_taken`、`already_joined` | 席位已占用，或同一个 `joinKey` 已占另一席位 |
| 409 | `waiting_for_players` | 等待两边的程序完成入座 |
| 409 | `players_locked`、`seat_empty` | 改名仅适用于本局已入座且还未走棋的席位 |
| 422 | `illegal_move` | 从该版本的 `legalMoves` 中选择 |
| 422 | `invalid_players` | 检查名称是否有效，且与对方不同 |
| 503 | `subscriber_limit`、`command_limit`、`closed` | 稍后重连。最多允许 8 个并发 SSE 订阅，命令另有 8 个并发名额 |

## 桌面走棋

用鼠标点击棋子和落点，也可用方向键与回车操作。绿色圈标出吃子后对手无法立即吃回的目标，橙色圈标出当前可能被吃的己方棋子。点击建议走法可预览箭头。人机模式由玩家执红。插件模式中，窗口显示棋局与提示，落子通过接口提交。
