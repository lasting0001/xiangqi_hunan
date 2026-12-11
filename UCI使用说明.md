# UCI / UCCI 接入说明

> **v2.0 起提供 C# 单文件版**：`HunanSampler.exe`（约 0.9 MB，内置先验表）+
> 同级 `engine\` 目录（引擎 + NNUE）。不需要 Python，也不需要 .NET SDK，
> Win10/11 自带 .NET Framework 4.8 直接跑。构建、验证与目录结构见 `README.md` §9。
>
> 下文按 Python 版（v1.5，产物在 `dist\`）描述；两版协议行为、选项、时间控制
> 完全一致，只有"怎么构建/多大/多快"不同。

## 0. 先说清楚它是什么

这是一台**拟人采样器**，不是强力引擎。

- 它内部调用 Duffish 3 取分，然后按"棋谱先验 + 引擎打分 + 温度"三层分布**采样**一步棋。
- 默认配置（Temperature 100）下，它的棋力**明显低于 Duffish 3 本体**——这是设计目标，不是 bug。它要产出的是"像人下的棋"，不是"最强的棋"。
- 想要强度，把 `Temperature` 调到 25 以下，它就退化成接近纯引擎最优着（见 §3 配置 B）。

支持 **UCI 和 UCCI 双协议**，靠第一条命令自动识别（收到 `uci` 回 `uciok`，收到 `ucci` 回 `ucciok`）。国内象棋 GUI 大多说 UCCI，需要 UCI 的也能用。

---

## 1. 启动

### 方式一：exe（推荐，GUI 只认可执行文件就用这个）

已经把整个引擎打包成 Windows 可执行文件，**不需要装 Python**，也不依赖项目目录：

| 产物 | 说明 |
|---|---|
| `dist\HunanSampler.exe` | **单文件，约 14 MB**。拷到任何地方都能直接加载，首选 |
| `dist\HunanSampler\HunanSampler.exe` | 目录版，启动快一倍（0.6 s），但必须连同同级的 `_internal\` 一起拷走 |

exe 里已经内置了 `data/book.pkl`、`data/params.json`、`Duffish3_bmi2.exe` 与 NNUE，
所以**不需要**再把引擎和先验表放在旁边。

想换引擎、换先验表又不想重新打包时，把 `ENGINE` 换成你自己的一套放进 exe 同级即可，
查找顺序是：环境变量 → exe 同级目录 → 打包内置 → 源码仓库目录。

```
<exe 同级>\data\params.json            # 覆盖先验表与拟合参数
<exe 同级>\引擎\Duffish3\*.exe + *.nnue  # 覆盖内部引擎
```

环境变量：`XIANGQI_DATA_DIR`、`XIANGQI_ENGINE_DIR`、`XIANGQI_ENGINE_EXE`。

### 方式二：bat（开发用）

`hunan_uci.bat` 会自动找 `python`、`py -3`，再退到硬编码路径，然后 `cd` 到项目根目录跑
`python -m xq.uci_engine`。GUI 的文件对话框如果过滤掉了 `.bat`，就用 exe，或者用方式三。

### 方式三：GUI 里填命令 + 参数

有些 GUI（兵河五四、Arena）允许填完整命令行和工作目录，那就绕开 bat：

| 字段 | 值 |
|---|---|
| 引擎文件 / 命令 | `C:\envs\Python313\python.exe`（改成你实际的 python 路径） |
| 参数 | `-m xq.uci_engine` |
| 工作目录 | `D:\Files\Work\AISpace2\xiangqi_hunan` |

### 方式四：命令行自测

```bash
cd /d/Files/Work/AISpace2/xiangqi_hunan
printf 'ucci\nisready\nposition startpos\ngo depth 6\nquit\n' | dist/HunanSampler.exe
```

正常输出应包含 `ucciok` / `readyok` / `bestmove xxxx`。调试信息全部走 stderr，不会污染协议流。

**启动耗时（v1.2 起）**：

| 阶段 | 单文件版 | 目录版 |
|---|---|---|
| 进程起到 `ucciok`（握手） | 约 0.37 s | 约 0.09 s |
| 到 `readyok`（先验表 + 引擎 + NNUE 就绪） | 约 0.6 s | 约 0.45 s |

v1.2 起把「载先验表 / 拉引擎 / 加载 NNUE」全部挪到后台线程，**握手不再等初始化**，
所以 GUI 的加载超时基本不会再踩到；`isready` 最多为初始化等 1.5 s，超时也会先回 `readyok`。

自检与日志见 **§9**：

```bash
dist\HunanSampler.exe --diag     # 打印各阶段耗时
dist\HunanSampler.exe --version  # 版本号
```

---

## 2. 参数

| 参数 | 类型 | 默认 | 范围 | 作用 |
|---|---|---|---|---|
| `Hash` | spin | 64 | 1–4096 | 引擎哈希表 MB |
| `Threads` | spin | 1 | 1–32 | 引擎搜索线程 |
| `Depth` | spin | 6 | 2–16 | 搜索深度，决定 Δcp 精度与单步耗时 |
| `MultiPV` | spin | 8 | 2–24 | 候选宽度，同时是命中率的天花板 |
| `Level` | spin | 2 | 1–3 | 选哪一桶参数：3=`t1` 全国个人赛，2=`t2` 联赛/团体，1=`t3` 杯赛/快棋 |
| `Temperature` | spin | 100 | 10–1000 | 温度倍率，**100 = 拟合值**。越小越确定，越大越随机 |
| `BookWeight` | spin | -1 | -1–100 | 棋谱先验权重 %，**-1 = 跟随 Level** |
| `BookEnabled` | check | true | — | 关掉则退化为"纯引擎 + 温度" |
| `BookFile` | string | auto | — | 先验表路径，默认 `data/book.pkl` |
| `RepeatBan` | spin | 3 | 0–20 | **重复禁令**：不许走成同一局面的第 N 次出现，**0 = 关闭**。3 = 三次重复 |
| `ThinkRandomMin` | spin | 0 | -30000–30000 | 补齐抖动的下限 ms，**可为负** |
| `ThinkRandMax` | spin | 0 | -30000–30000 | 补齐抖动的上限 ms，**可为负** |
| `Seed` | spin | 0 | 0–999999 | 随机种子，固定后同局面同参数结果可复现 |

### RepeatBan：怎么避开长将 / 长捉

Duffish3 本身**没有**棋规选项（对比皮卡鱼的 `Repetition Rule`，它只有 `DrawValue` 和固定的 60 回合限着）。
所以规则规避放在采样层做，只做一件事：**不许走成同一局面的第 N 次重复**。

长将和长捉在实战中必然形成局面循环（车捉炮、炮躲、车再捉，局面回到原样），
所以这一条能同时挡住绝大多数长将、长捉，**不需要判"捉"**——也就不涉及"兑/跟/献"的误杀问题。

- `RepeatBan=3`（默认）：走成第三次重复的着法一律不选。
- `RepeatBan=5`：贴近天天象棋的"非将非捉重复 5 次判和"口径。
- `RepeatBan=0`：完全关闭，恢复 v1.4 的行为。

首选着法被禁时不是"取第二名"，而是用 UCI 的 `searchmoves` 在"合法且不重复"的集合里**重搜一次**，
让引擎真的重新规划。日志里会留一行 `重复禁令 N=3：首选 xxxx 被禁，在 N 个合法着里重搜`。

### 关于 Level 的老实话

`Level` 1/2/3 的差别**很小**——拟合出来的 `T` 只差 16%（0.698 / 0.810 / 0.810），`w_b` 差 6pp（0.50 / 0.50 / 0.56）。

原因：三个桶的语料全是全国个人赛 / 象甲 / 队际赛，棋手都是大师级，强度本来就拉不开。**真正能调棋力的是 `Temperature`，不是 `Level`。** 别指望靠 Level 从"大师"降到"业4"。

### Temperature 实测（同一局面、同一深度）

| Temperature | 实际 T | 最优着概率 | 观感 |
|---|---|---|---|
| 10 | 0.081 | 1.0000 | 完全等于引擎最优，不再拟人 |
| 25 | 0.203 | 0.9918 | 偶尔换一步，近似强引擎 |
| 50 | 0.405 | 0.8930 | 有选择但基本合理 |
| **100** | 0.810 | 0.6436 | **拟合值，最像人** |
| 200 | 1.621 | 0.4013 | 会出明显次优着 |
| 400 | 3.241 | 0.2550 | 接近乱走，仅供娱乐 |

---

## 3. 三套典型配置

**A. 拟人陪练（默认档）**
```
Level 2 · Temperature 100 · Depth 6 · MultiPV 8
```
单步约 15 ms。走法分布最接近大师对局统计，会有"人的犹豫感"。

**B. 实战对弈（要强度）**
```
Level 3 · Temperature 25 · Depth 10 · MultiPV 8
```
最优着概率 ~0.99，约等于引擎最优着，单步约 360 ms。这个档位下"拟人"基本失效，只是套了个壳。

**C. 复盘分析**
```
Level 3 · Temperature 10 · Depth 12
```
单步约 1.7 s，输出确定性的最优着，当分析引擎用。

---

## 4. 各 GUI 接入

协议一致性说明：本引擎对以下命令均有响应，未实现的一律静默忽略，不会卡死 GUI。

`uci` `ucci` `isready` `ucinewgame` `setoption` `position` `banmoves` `go` `stop` `ponderhit` `quit`

支持 `go depth N` / `go infinite` / `go time N` / `go movetime N` / `go wtime btime …`。**不支持思考 ponder**（不会在 `bestmove` 里带 `ponder xxx`），GUI 自然会关掉后台思考。

### 时间控制怎么执行（v1.3 起，v1.4 调整补齐口径）

搜索本身是"按 Depth 出固定工作量"，所以时间预算要分两步花，两步都只在 GUI **真的给了预算**时启用：

| 步骤 | 做什么 | 目的 |
|---|---|---|
| **A 兜底** | 按标定表估算该 Depth 的耗时，装不下预算就逐层降深度（最低 4） | 绝不超时判负，宁可这一步变弱 |
| **B 补齐** | 出分后补一段停顿，**目标时长 = 棋软预算 + 随机抖动**，抖动取自 `[ThinkRandomMin, ThinkRandMax]`，最终夹进 `[100, 30000]` ms | 不会 10ms 落子，节奏像人 |

- `movetime N` → 预算 = N；`time N`（UCCI）→ 预算 = N。
- `wtime/btime` → 预算 = 剩余 /（`movestogo` 或 30/20）+ 0.7×加秒，且不超过剩余的 20%（快棋 12%）。
- `go depth N`、`go infinite`、`go ponder` 一律**不介入**——没有时间预算就不补，它们是"要固定深度"或"算到被叫停"。
- 补齐期间收到 `stop` / `position` 会立刻中断，不会拖着不回。
- 标定表（Depth→耗时）用实测值做非对称 EMA（涨得快、落得慢），换机器会自动收敛。
- 抖动默认 0，也就是"预算多少就补多少"。想更像人就把 `ThinkRandomMin` 设成负数（有时提前落子），
  `ThinkRandMax` 设成正数（有时想久一点），例如 `-800 / +200`。

**两个随机参数怎么用**

| 配置 | 效果 |
|---|---|
| `0 / 0`（默认） | 严格用满预算，每步一样长，节奏最"机器" |
| `-800 / +200` | 每步在 预算-800 ~ 预算+200 之间随机，接近人类长考/快出的分布 |
| `-2000 / -500` | 一律提前落子，整体比预算更快，适合快棋保时间 |
| `+500 / +1500` | 一律多想一想，适合慢棋装深算 |

> 最终时长会被夹进 `[100, 30000]` ms：预算 0 也不会变成"秒回"，预算十分钟也不会真等十分钟。

### 兵河五四
1. `引擎` → `引擎管理` → `添加`
2. 文件选 `dist\HunanSampler.exe`
3. 协议选 **UCI**（也可 UCCI，两者都认）
4. 确定后引擎列表出现 `Hunan Sampler 1.5`，参数在 `引擎参数` 里调

### 象棋巫师（XQWizard）
象棋巫师走 **UCCI**。`对弈` → `引擎设置` → 浏览到 `dist\HunanSampler.exe`，协议选 UCCI。
现在给的是 `.exe`，文件对话框不会再把它过滤掉。

### Arena
`Engine` → `Install New Engine…` → 选 `dist\HunanSampler.exe` → 协议点 **UCI** → `OK`。

### 弈天 / 其他 UCCI 平台
按 UCCI 引擎注册，直接指向 `HunanSampler.exe`。

> 以前 `.bat` 被文件对话框挡住的坑，换成 exe 后不存在了。

---

## 5. 性能

| 项目 | 实测 |
|---|---|
| 握手（进程起→`ucciok`，单文件） | 0.37 s |
| 握手（进程起→`ucciok`，目录版） | 0.09 s |
| 就绪（单文件 / 目录版 / 源码） | 0.6 s / 0.45 s / 0.42 s |
| 单步 depth 6 / MultiPV 8 | 15 ms |
| 单步 depth 8 / MultiPV 8 | 92 ms |
| 单步 depth 10 / MultiPV 8 | 358 ms |
| 单步 depth 12 / MultiPV 8 | 1.69 s |
| 内存（先验表 + 引擎） | 约 200 MB |

单步耗时受时间预算约束（v1.3 起）：`go movetime 2000` 会在 2000 ms 左右回（默认抖动 0，等于用满预算）；
`go depth N` 没给预算，仍然"算完就返回"。

| 场景 | 实测（同机） |
|---|---|
| `go movetime 200` | 200 ms |
| `go movetime 800` | 800 ms |
| `go movetime 2000` | 2000 ms |
| `go movetime 400` + 抖动 `+400` | 801 ms |
| `go movetime 600` + 抖动 `-300` | 300 ms |
| `go movetime 50`（低于下界） | 101 ms |
| `go wtime 8000 btime 8000 movestogo 20` | 400 ms（预算 400） |
| `go wtime 800 btime 800`（快没时间） | 101 ms（夹到 100） |
| `Depth 16` + `go movetime 400` | 自动降到 depth 9，400 ms |
| `go depth 6`（无时间参数） | 19 ms（不补齐） |

---

## 6. 故障排查

| 现象 | 原因 | 处理 |
|---|---|---|
| 加载后立刻退出 | 用了目录版却只拷了 `HunanSampler.exe`，缺 `_internal` | 整个 `dist\HunanSampler\` 一起拷，或改用单文件版 |
| GUI 提示「引擎未在预期时间内响应」 | 加载超时 / 命令没回 / 单步太慢 | 见 **§9**：先看 `HunanSampler.log`，再跑 `--diag`，必要时换目录版 |
| 加了引擎却不出现 | 杀软把单文件 exe 的自解压行为判成可疑 | 加白名单，或改用目录版 |
| 有 `uciok` 但 `go` 后无 `bestmove` | 内置引擎被拦或 NNUE 缺失 | 看 stderr 的"引擎 …"路径；也可用同级 `引擎/Duffish3/` 覆盖 |
| 第一步就报 `bestmove 0000` | 无合法着（已被将死/困毙）或 FEN 送错 | 正常行为；FEN 错了看 stderr 的解析告警 |
| 棋走得明显很怪 | `Temperature` 太高 | 降到 50 或 25 |
| 每步太慢 | `Depth` 太高 | 降到 6 |
| 参数改了没生效 | 部分 GUI 需要重启引擎 | `ucinewgame` 或重新加载 |
| 想复现某一盘 | 随机种子 | 设 `Seed` 为固定值 |
| 提示 `先验表载入` 后先验没作用 | `book.pkl` 路径不对 | 设 `BookEnabled false` 先排除，或指定 `BookFile` |

先验表缺失时引擎不会崩，只是退化成"纯引擎 + 温度"。

---

## 7. 已知限制

1. **`Level` 几乎没有棋力区分度**（见 §2），别当强度旋钮用。
2. **Temperature > 200 属于外推**：拟合目标是人着法的平均可预测性 38%，往高调只是加噪声，没有数据支撑"业4 就是这个噪声水平"。
3. **没有真正的后台思考**：`go ponder` / `ponderhit` 有应答、不会卡死 GUI，但 `bestmove` 后面不会带 `ponder xxx`，所以 GUI 会关掉自己的后台思考，长考类对局略吃亏。
4. **候选集限定在引擎 MultiPV 前 N**，人类着法落在其外的约 6%，这部分必然失手。
5. **只挡"重复"，不判"长捉"**：v1.5 的 `RepeatBan` 靠"不许走成第 N 次重复"间接挡掉长将/长捉，不做亚象联那套"捉/兑/跟/献"的定性裁决，因此不会误杀合法的长兑、长跟，也不会识别"分捉多子"这类不循环的违规。60 回合自然限着仍未实现。
6. **重复计数依赖历史**：GUI 若只发 `position fen <当前局面>`，本引擎会靠"我方上一步 + 反推对方一步"把 hash 链续上；但若中间换对手、导入棋谱、或对方走了两步以上，历史会重置，计数从头开始（日志里有 `历史无法续接…重置为 N 步`）。发 `position startpos moves ...` 的 GUI 不受影响。
7. **打包后路径自动解析**：exe 同级 → 打包内置 → 源码仓库，中文目录已实测可用；只有想指向别处的引擎/先验表时才需要设置 `XIANGQI_ENGINE_DIR` / `XIANGQI_DATA_DIR`。
8. **A 兜底会降深度，而降深度会改标定**：`τ`/`T` 是在 depth 6 拟合的，被预算压到 depth 4~5 时着法分布会比标定值更随机（这一步偏弱、偏野）。这是"宁可弱不可超时"的代价；想避免就调大 `Depth` 的时间预算（提高 `movetime` 或让 GUI 多给时间）。
9. **B 补齐是"装出来的思考"**：停顿不改着法，只改节奏。真长考（`go infinite` + `stop`）仍然不走补齐逻辑。
10. **抖动默认 0 = 用满预算，贴着上限走**：`wtime` 折算出的预算本身就是"这一步该花多少"，默认不抖就每步都花满，遇到 GUI 计时偏严可能踩线。稳妥做法是把 `ThinkRandomMin` 设成负数（如 `-500`）留出余量。
11. **夹紧会突破预算**：预算低于 100 ms（例如读秒只剩 800 ms）时，最终时长仍会被抬到 100 ms，这是数值保护而非预算，快棋残局要留意。

---

## 8. 打包与自测

改完代码要重新出 exe：

```bash
python tools/build_exe.py            # 单文件 + 目录版都打
python tools/build_exe.py --onefile  # 只打单文件
python tools/build_exe.py --onedir   # 只打目录版
```

打包脚本做的事：PyInstaller 单文件/目录模式 + 把 `data/book.pkl`、`data/params.json`、
`引擎/Duffish3/*.exe`、`*.nnue` 一起塞进包内（包内目录名统一为 `data/`、`engine/`，避开中文路径）。

跑完整协议测试（50 项，含握手、走子合法性、infinite/stop、ponder、将死回 0000、
重复禁令、历史重建、80 手连下、垃圾命令容错、协议纯净度、时间控制、无残留进程、
中文路径、无 Python 依赖等）：

```bash
python tools/test_engine.py                                  # 测单文件 exe
python tools/test_engine.py --exe dist/HunanSampler/HunanSampler.exe
python tools/test_engine.py --python                         # 测源码模式
```

最近一次结果（v1.5）：单文件 **50/50**、目录版 **50/50**、源码 **48/48**。

---

## 9. GUI 报「引擎未在预期时间内响应」怎么查

这个提示只说明「GUI 在某条命令上等超时了」，得先确定是哪一条。三条线索：**日志 → 自检 → 换目录版**。

### 9.1 日志（默认就开，不用配置）

每次启动都会追加写日志，落点按顺序取第一个可写的：

1. 环境变量 `HUNAN_LOG` 指定的文件或目录（`HUNAN_LOG=off` 关闭）
2. exe 同级的 `HunanSampler.log`
3. `%TEMP%\HunanSampler.log`

启动时 stderr 第一行会打出实际路径，形如 `[hunan] v1.2 日志: D:\...\HunanSampler.log`。

每行格式：`[时:分:秒.毫秒 +从进程内起算的ms] 内容`，其中 `>>` 是 GUI 发来的命令、`<<` 是引擎回的行、`!!` 是诊断。片段：

```
[18:46:01.771 +      14ms] ==========================================================================
[18:46:01.771 +      14ms] session pid=19888 argv=['...\HunanSampler.exe']
[18:46:01.771 +      14ms] frozen=True app_dir=D:\...\dist\HunanSampler
[18:46:01.771 +      14ms] data=D:\...\_internal\data
[18:46:01.771 +      14ms] engine=D:\...\_internal\engine\Duffish3_bmi2.exe
[18:46:01.774 +      17ms] >> ucci
[18:46:01.774 +      17ms] << ucciok
[18:46:01.774 +      17ms] 握手 ucci 回复于 17ms（阈值 500ms）
[18:46:01.775 +      17ms] >> isready
[18:46:01.795 +      38ms] init 先验表 20ms（61860 局面）
[18:46:02.192 +     435ms] 引擎就绪 397ms
[18:46:02.192 +     435ms] init 完成 total=418ms
[18:46:02.193 +     435ms] << readyok
[18:46:02.193 +     435ms] isready 因初始化等待 418ms
[18:46:03.104 +    1347ms] >> go depth 8
[18:46:03.302 +    1545ms] << bestmove h2e2
[18:46:03.302 +    1545ms] bestmove h2e2 用时 198ms depth=8
```

按现象对号入座：

| 日志里看到 | 说明 | 处理 |
|---|---|---|
| 完全没有 `>> ucci`（或只有 session 头） | GUI 没把命令送进来，或进程被拦 | 换目录版；检查杀软；确认 GUI 里填的是 exe 全路径 |
| 有 `>> ucci` 但没有 `<< ucciok` | 握手超时，进程起了但没跑到应答 | 看 `session`/`init` 行时间；多为自解压被杀软拖住 |
| `<< ucciok` 正常，`>> isready` 后很久才 `<< readyok` | 初始化慢 | 看 `init 引擎 XXXms`；超过 1.5 s 会先回 readyok |
| `>> go` 之后很久才有 `<< bestmove` | 单步太慢 | 看「bestmove … 用时 Xms」；把 `Depth` 降到 6 |
| `>> go` 之后**始终**没有 `<< bestmove` | 搜索线程异常或引擎卡死 | 搜 `搜索异常` / `引擎启动失败` |

> 把整段日志发出来就能定位。日志 2 MB 自动轮转成 `.log.1`，不会无限涨。

### 9.2 一条命令自检

```bash
dist\HunanSampler.exe --diag
```

打印数据/引擎路径与各阶段实测耗时（参数、先验表、引擎+NNUE、试搜索）。参考值：

```
参数          1 ms
先验表       22 ms（61860 局面）
引擎NNUE    385 ms
试搜索       25 ms  depth 6 -> h2e2
合计        407 ms（单文件版还要加进程自解包，约 0.6~1.2 s）
```

`引擎NNUE` 明显偏大（>1 s）说明机器慢或盘慢，此时优先用目录版。

### 9.3 单文件 vs 目录版

单文件版每次启动都要把 14 MB 自解压到 `%TEMP%`，杀软还会再扫一遍；目录版原地加载。实测同一台机器：

| | 握手（进程起→ucciok） |
|---|---|
| `dist\HunanSampler.exe`（单文件） | 约 370 ms |
| `dist\HunanSampler\HunanSampler.exe`（目录版） | 约 90 ms |

**GUI 对加载特别敏感就直接用目录版**，把整个 `HunanSampler\` 文件夹拷过去即可。

### 9.4 v1.2 相对 v1.1 的改动（就是为这个提示做的）

- 握手与初始化解耦：`ucci`/`uci` 立刻回，重活放后台线程（此前要等 NNUE 加载完才回）。
- `isready` 最多等初始化 1.5 s，超时也先回 `readyok`，不让 GUI 空等到超时。
- 搜索全部改为可中断的工作线程：深度调高后 GUI 发 `stop` 能立刻生效，不再等整段算完。
- 新增日志与 `--diag`，见上。

### 9.5 v1.3 相对 v1.2 的改动

- **时间控制真正生效**：`movetime` / `wtime btime` 不再被丢弃。A 兜底按预算压深度防超时，B 补齐按预算垫停顿防秒下。
- 新增选项 `ThinkMax`（默认 2500 ms）：单步停顿上限，设 0 关闭补齐。（v1.4 已移除，见 §9.6）
- Depth→耗时标定表用实测值做非对称 EMA 自校准，换机器不用重标。
- 日志里 `go` 行新增 `budget=` / `target=`，`bestmove` 行同时打出两者，方便核对是否按预算走。
- 测试从 35 项扩到 45 项，新增 5 项时间控制用例。

### 9.6 v1.4 相对 v1.3 的改动

- **补齐口径改了**：不再按"预算 × 35%~75%"打折，改为 **目标时长 = 棋软预算 + 随机抖动**，
  最终夹进 `[100, 30000]` ms。默认抖动 0，也就是预算多少就补多少。
- **移除 `ThinkMax`**，新增 `ThinkRandomMin` / `ThinkRandMax`（单位 ms，可为负，默认 0）。
  抖动区间填反了会自动按区间处理，不会报错。
- `info string` 行新增 `budget=` / `target=`，GUI 日志里直接能看到这一步"应该"花多久。
- 测试新增「随机抖动」「时长数值保护」两项，时间控制用例共 7 项。

### 9.7 v1.5 相对 v1.4 的改动：棋规合规

背景：Duffish3 没有棋规选项，实测在必败局面下会把"长将循环"评为 **+124 分**（同期次选是 `mate -6`），
也就是**主动求长将**；而封装层又把 FEN 的 halfmove 恒写成 0、每次 `position` 都重建棋盘，
连"这局面出现过几次"都数不出来。结果是实战里频繁长将、长捉。

v1.5 只做两件事，不加"捉"的定性判定（用户明确要求不比平台更严）：

- **历史重建**：`position` 的四种形态都能把 hash 链接上——全量 `moves` 重放、`fen + moves` 续接、
  只发当前 FEN 时反推对方一步、悔棋/换局回退或重置。`info string` 里新增 `hist=<链长>` 便于核对。
- **重复禁令 `RepeatBan`**（默认 3，0 关闭）：候选里凡会造成第 N 次重复的一律剔除；
  首选被禁时用 `searchmoves` 在合法集合里**重搜**，不是"取第二名"。

验收：新增 3 项测试（重复禁令、重复禁令边界、历史重建），共 50 项，单文件/目录版 50/50、源码 48/48。
重复禁令用例是实测构造的：黑方双车劣势、唯一好棋是车长将，关闭时走 `f1f0`、开启时改走 `f1b1`。
