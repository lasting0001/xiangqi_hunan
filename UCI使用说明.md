# UCI / UCCI 接入说明

## 0. 先说清楚它是什么

这是一台**拟人采样器**，不是强力引擎。

- 它内部调用 Duffish 3 取分，然后按"棋谱先验 + 引擎打分 + 温度"三层分布**采样**一步棋。
- 默认配置（Temperature 100）下，它的棋力**明显低于 Duffish 3 本体**——这是设计目标，不是 bug。它要产出的是"像人下的棋"，不是"最强的棋"。
- 想要强度，把 `Temperature` 调到 25 以下，它就退化成接近纯引擎最优着（见 §3 配置 B）。

支持 **UCI 和 UCCI 双协议**，靠第一条命令自动识别（收到 `uci` 回 `uciok`，收到 `ucci` 回 `ucciok`）。国内象棋 GUI 大多说 UCCI，需要 UCI 的也能用。

---

## 1. 启动

### 方式一：bat（推荐）

本机没有 C 编译器和 PyInstaller（pip 源也不通），**打不出 .exe**。用 `hunan_uci.bat`：

```
D:\Files\Work\AISpace2\xiangqi_hunan\hunan_uci.bat
```

bat 会自动找 `python`、`py -3`，再退到硬编码路径，然后 `cd` 到项目根目录跑 `python -m xq.uci_engine`。

### 方式二：GUI 里填命令 + 参数

有些 GUI（兵河五四、Arena）允许填完整命令行和工作目录，那就绕开 bat：

| 字段 | 值 |
|---|---|
| 引擎文件 / 命令 | `C:\envs\Python313\python.exe`（改成你实际的 python 路径） |
| 参数 | `-m xq.uci_engine` |
| 工作目录 | `D:\Files\Work\AISpace2\xiangqi_hunan` |

### 方式三：命令行自测

```bash
cd /d/Files/Work/AISpace2/xiangqi_hunan
printf 'ucci\nisready\nposition startpos\ngo depth 6\nquit\n' | python -m xq.uci_engine
```

正常输出应包含 `ucciok` / `readyok` / `bestmove xxxx`。调试信息全部走 stderr，不会污染协议流。

**启动耗时 0.36 秒**（含 NNUE 加载），GUI 首次加载会稍等一下。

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
| `Seed` | spin | 0 | 0–999999 | 随机种子，固定后同局面同参数结果可复现 |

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

### 兵河五四
1. `引擎` → `引擎管理` → `添加`
2. 文件选 `hunan_uci.bat`
3. 协议选 **UCI**（也可 UCCI，两者都认）
4. 确定后引擎列表出现 `Hunan Sampler`，参数在 `引擎参数` 里调

### 象棋巫师（XQWizard）
象棋巫师走 **UCCI**。`对弈` → `引擎设置` → 浏览到 `hunan_uci.bat`，协议选 UCCI。
若文件对话框过滤掉了 `.bat`，改用"方式二"填 `python.exe -m xq.uci_engine`，工作目录设成项目根。

### Arena
`Engine` → `Install New Engine…` → 文件框里直接输入完整路径（Arena 允许手输）→ 协议点 **UCI** → `OK`。

### 弈天 / 其他 UCCI 平台
按 UCCI 引擎注册，命令行同上。注意弈天客户端对引擎可执行文件扩展名可能有限制，受限时用"方式二"的 `python.exe` + 参数形式。

> `.bat` 被文件对话框挡住是常见问题。绕过办法有两种：把 GUI 指向 `python.exe` 并加参数；或者你自己装个 MinGW / PyInstaller 把它包成 `.exe`（本机 pip 源不通，这一步我没法代做）。

---

## 5. 性能

| 项目 | 实测 |
|---|---|
| 启动（含 NNUE） | 0.36 s |
| 单步 depth 6 / MultiPV 8 | 15 ms |
| 单步 depth 8 / MultiPV 8 | 92 ms |
| 单步 depth 10 / MultiPV 8 | 358 ms |
| 单步 depth 12 / MultiPV 8 | 1.69 s |
| 内存（先验表 + 引擎） | 约 200 MB |

单步耗时与时间控制无关——`go movetime 3000` 也是算完就返回，不会故意拖到 3 秒。GUI 不会因此判超时。

---

## 6. 故障排查

| 现象 | 原因 | 处理 |
|---|---|---|
| 加载后立刻退出 | 找不到 python | 命令行跑一次 bat，看它的提示；把 python 目录加进 PATH |
| 有 `uciok` 但 `go` 后无 `bestmove` | 引擎或 NNUE 缺失 | 确认 `引擎/Duffish3/Duffish3_bmi2.exe` 和 `xiangqi-agg20260512.nnue` 都在 |
| 第一步就报 `bestmove 0000` | 无合法着（已被将死） | 正常行为 |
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
3. **不支持 ponder**，后台思考不可用，长考类 GUI 会略吃亏。
4. **候选集限定在引擎 MultiPV 前 N**，人类着法落在其外的约 6%，这部分必然失手。
5. **没有 60 回合自然限着**，靠"重复 3 次 + 300 手"终止，长将/长捉的判罚依赖 GUI 侧。
6. 项目路径含中文（`引擎/`）已验证可用，但换机器时若 NNUE 路径变动，需同步改 `xq/uci.py` 顶部的 `ENGINE_EXE` / `ENGINE_CWD`。
