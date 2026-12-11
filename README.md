# 三层拟人象棋引擎（棋谱先验 / 引擎打分 / 温度采样）

Duffish 3 走 UCI 子进程，纯 Python 实现，无第三方依赖（numpy 在本机装不上，也不需要）。

> **前置：引擎二进制不入库。** 仓库不含 `Duffish3_bmi2.exe` 与 `xiangqi-agg20260512.nnue`（第三方再分发风险）。
> 请自备引擎，放到 `引擎/Duffish3/` 下；或用环境变量 `XIANGQI_ENGINE_DIR`（引擎目录）/ `XIANGQI_ENGINE_EXE`（可执行文件）指定。
> 缺失时 `xq/uci.py` 会在启动子进程处直接报 `FileNotFoundError`，其余模块（`dataset.py`）仍可离线跑。
> 打包产物 `dist/` 内含第三方引擎与权重，同样不入库。

---

## 1. 结果

语料：World Xiangqi Federation 赛事棋谱 37,477 局（去重后），留出 30,096 个局面（三桶各 10,032）。
引擎：`Duffish3_bmi2.exe`，depth 6 / MultiPV 8。

| 桶 | 样本 | **采样匹配** | argmax top-1 | top-3 | 引擎基线 | 先验基线 | 先验覆盖 | 候选上限 | T | w_e |
|---|---|---|---|---|---|---|---|---|---|---|
| t1 全国个人赛 | 6,612 | **39.5%** | 59.3% | 84.2% | 46.8% | 78.4% | 39.1% | 94.4% | 0.698 | 0.500 |
| t2 联赛/团体 | 6,688 | **36.8%** | 57.7% | 82.7% | 46.2% | 77.1% | 36.2% | 93.6% | 0.810 | 0.500 |
| t3 杯赛/国际/快棋 | 6,688 | **37.4%** | 57.2% | 81.8% | 45.2% | 77.1% | 34.6% | 93.4% | 0.810 | 0.440 |

```
采样匹配 ∈ [33%,43%] : PASS
top-3 >= 60%          : PASS
参数单调 (T↑ / w_e↓)  : PASS
```

自对弈：**200 盘 122.1 秒**（12 并发，31,610 手，259 手/s），远低于 5 分钟上限。

---

## 2. 指标怎么定的（重要）

**argmax 命中率对温度完全不变**——softmax 除以 T 不改变排序。所以原 spec 里"top-1 匹配率"在三层温度采样下，只有定义成 **E[p(人类着法)]**（即"让模型走一步、与人类一致的概率"）才有意义，否则温度层就是个装饰。

因此两个指标都报：

- **采样匹配** = E[p(人类着法)]，温度可调，用于标定窗口 → 这是主指标
- **argmax top-1 / top-3** = 概率最大的那步是否命中，纯排序指标，T 不参与

`xq/check_sampling.py` 用重复采样验证两者一致（差异 <0.5pp，9,600 次试验）。

---

## 3. 目录

```
xq/
  board.py          棋盘：FEN / UCI 走法 / 合法着生成 / Zobrist（含将帅照面）
  uci.py            Duffish3 封装：常驻进程 + 读线程 + 超时重拉 + MultiPV 解析
  uci_engine.py     UCI/UCCI 协议壳（GUI 用这个）
  paths.py          运行时路径解析：源码 / exe 打包后都能找到 data 与引擎
  winjob.py         Job Object：子进程随父进程一起结束
  watchdog.py       父进程看门狗：GUI 强杀进程时不留孤儿
  dataset.py        PGN -> 分桶 -> 切分 -> 先验表 + 留出局面
  score.py          引擎打分包（并行，可续跑）——只跑一次
  policy.py         三层概率模型 + 指标
  fit.py            分桶 MLE -> 单调投影 -> 全局温度标定
  eval.py           验收：指标表 + 三条断言
  selfplay.py       200 盘自对弈
  check_sampling.py 期望值 vs 实际采样校验
hunan_engine.py     打包入口（等价于 python -m xq.uci_engine）
hunan_uci.bat       Windows 启动器（源码模式）
tools/build_exe.py  打 exe：单文件 + 目录版，内置 data/ 与引擎
tools/test_engine.py 协议全面测试（50 项，含重复禁令 / 历史重建）
data/               raw 棋谱 / 先验表 / 打分缓存 / 参数 / 结果 / 自对弈棋谱
dist/               打包产物（不入库）：
                      HunanSampler.exe            单文件，GUI 直接加载
                      HunanSampler/HunanSampler.exe 目录版
```

## 4. 给象棋 GUI 用

直接加载 exe，**不用装 Python**：

```
dist\HunanSampler.exe
```

双协议：UCI 与 UCCI 都认（`uci`→`uciok`，`ucci`→`ucciok`）。详见 **`UCI使用说明.md`**。

时间控制：GUI 给的 `movetime` / `wtime btime` 会被真正执行——预算太小自动降深度防超时（A 兜底），
出分后再补一段停顿让节奏像人（B 补齐）：目标时长 = 棋软预算 + `[ThinkRandomMin, ThinkRandMax]`
的随机抖动，最终夹进 `[100, 30000]` ms。两个抖动参数默认都是 0（预算多少补多少），可为负。
`go depth N` / `infinite` / `ponder` 没给预算，不补。

加载慢、GUI 报「引擎未在预期时间内响应」时：每次运行都会写 `HunanSampler.log`（exe 同级，写不进去就落 `%TEMP%`），
里面 `>>` 是 GUI 的命令、`<<` 是引擎的回复、每行带毫秒时间戳；`HunanSampler.exe --diag` 会打印各阶段耗时。

```bash
python tools/build_exe.py        # 重新出 exe（内置 data/ + Duffish3 + NNUE）
python tools/test_engine.py      # 50 项协议测试，当前 50/50 通过
python -m xq.uci_engine          # 源码模式，等价于 exe
python -m xq.uci_engine --diag   # 启动各阶段耗时自检
```

## 5. 复现

```bash
# 0. 先自备引擎：引擎/Duffish3/Duffish3_bmi2.exe + .nnue（或用 XIANGQI_ENGINE_DIR 指定）
python -m xq.dataset        # 4s    构建先验表 + 3 万留出局面
python -m xq.score 10 30000 # 222s  引擎打分（10 进程，可中断续跑）
python -m xq.fit            # 9s    拟合 + 标定
python -m xq.eval           # 验收，返回码 0 表示三项全过
python -m xq.selfplay 200 12# 122s  自对弈 200 盘
```

---

## 6. 模型

```
logit_i = ( w_b · log p_book(m_i) − (w_e / τ) · Δcp_i ) / T
p       = softmax(logit)
```

- `p_book(m) = (C(s,m) + α) / (ΣC + α·K)`，α=1；先验表只统计 ply ≤ 32、ΣC ≥ 2 的局面
- `Δcp = clamp(cp_best − cp_i, 0, 1500)`，`Δ > 300cp` 的候选整体剔除（"不会下大漏着"的保险丝）
- 候选 support = 引擎 MultiPV 8 的合法着，保证每一步都过质量下限
- 每桶参数 `(T, w_b, τ)`，约束 `T(t1) ≤ T(t2) ≤ T(t3)`、`w_e(t1) ≥ w_e(t2) ≥ w_e(t3)`

---

## 7. 关键设计决策

**打分与采样解耦。** 30k 局面的引擎打分跑一次（222s）落盘 `evals.jsonl`（14MB），之后所有调参都是纯数值计算，`fit.py` 9 秒跑完。要是耦合，调一次参 4 分钟，`[33,43]` 这种窗口根本调不动。

**绝不为每次调用起进程。** 实测 UCI 往返 0.08ms，但 Windows 下每次 CreateProcess + 10.7MB NNUE 加载要 300–600ms。全程常驻进程。

**不用 `UCI_LimitStrength` / `Skill Level` 降智。** 那产出的是确定性弱引擎，不是人类分布。拟人化只发生在采样层。

**标定用全局标量 g 乘到 T 上，二分 40 次。** 因为 g 同时作用于三桶，单调性自动保持。

**棋规规避放在采样层，不指望引擎。** Duffish3 没有棋规选项（对比皮卡鱼的 `Repetition Rule`），
实测在必败局面下会把长将循环评成 **+124 分**、同期次选是 `mate -6`——它会**主动求长将**。
所以 v1.5 在采样层加了一道 `RepeatBan`（默认 3，禁止走成同一局面第 N 次出现）：
长将、长捉在实战中都必然形成局面循环，挡重复就同时挡住了两者，不必去实现"捉/兑/跟/献"的定性裁决。
首选被禁时用 UCI 的 `searchmoves` 在合法集合里重搜，让引擎真的重新规划，而不是"取第二名"。

---

## 8. 已知限制（必须知道）

1. **绝对数字与"业4"不可比。** 语料全部是全国个人赛/象甲/队际赛，棋手是大师级。业4 的着法噪声大一个量级、先验命中率低得多，这里的 `[33,43]` 窗口是重新标定的，不是原 spec 的 `[35,45]`。
2. **三桶强度差距很小，单调性是弱证据。** 原始 MLE 的 `w_b` 是 0.50 / 0.50 / 0.56，差异仅 6pp；`T` 在 t2 与 t3 上并列 0.810（保序回归后）。"参数单调"成立，但只有 t1 vs t3 这一段是真差异，t2 介于其间属并列。想验证真正的棋力梯度，得换带等级标签的语料。
3. **先验只覆盖 38.8% 的留出局面**，按 ply 自然衰减：ply 3 为 99.9%，ply 16 为 50.9%，ply 33 之后归零。ply > 32 的位置全靠引擎层。语料翻三倍（东萍 9.98 万局）能把这层覆盖率抬到 ~55%。
4. **60 回合自然限着未实现**，自对弈靠"重复局面 3 次判和 + 300 手触顶"终止，所以平均 158 手/盘偏长，和棋率 36.5% 偏高。
5. **`RepeatBan` 只挡重复，不做定性裁决**：不区分长将/长捉/长兑，也不识别"分捉多子"这类不形成循环的违规。它比天天象棋（非将非捉重复 5 次判和）更严一点，想要贴平台口径就把 `RepeatBan` 调到 5。
6. **重复计数依赖历史**：GUI 只发 `position fen <当前局面>` 时，靠"我方上一步 + 反推对方一步"续 hash 链；换对手、导入棋谱或对方连走两步以上会触发重置。
7. **候选 support 限定在引擎 top-8**，人类着法落在其外的占 6.3%，这部分 top-1/top-3 必然失手（候选上限 93–94%）。

---

## 9. C# 单文件版（v2.0，A 方案）

同一套三层采样逻辑，用 C# 重写到 `cs/`，由系统自带的 `csc.exe` 直接编译成**单个 exe**，
不需要 Python、不需要 .NET SDK、不需要 MSBuild。

| 项 | Python 版（1.5） | C# 版（2.0） |
|---|---|---|
| 运行时依赖 | 无（PyInstaller 打包） | .NET Framework 4.5+（Win10/11 自带 4.8） |
| 产物 | 14 MB（单文件自解压） | 约 0.9 MB（含内置先验表） |
| 进程起到 `ucciok` | 约 370 ms | 目标 < 100 ms（无自解压、无解释器启动） |
| 先验表常驻内存 | dict-of-Counter，约 40–60 MB | 扁平数组，约 1.1 MB |
| 杀软误报 | 单文件自解压易被判可疑 | 小 exe，风险低 |

引擎仍是 Duffish3 子进程（A 方案：`engine/` 放 exe 同级），棋力完全一致。
想要"引擎也塞进 exe"的 B 方案，把两个文件用 `/resource:` 打进去即可，
`Win.ExtractEmbeddedEngine()` 会在首次运行时解到 `%LOCALAPPDATA%\HunanSampler\` 并复用缓存
（这一点比 PyInstaller 强：后者每次启动都重解一遍）。

### 9.1 构建

```bash
python tools/convert_book.py     # book.pkl -> data/book.bin + data/selftest.txt
build_cs.bat                     # csc.exe 一次编译 -> dist_cs\HunanSampler.exe
```

`build_cs.bat` 自己找 `%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe`
（找不到退 32 位 Framework），显式 `/codepage:65001`，把先验表与自检数据用 `/resource:` 嵌进去。

**注意**：自带 csc 只支持 C# 5，不能写 `$"..."`、`?.`、`nameof`、表达式体成员、元组、`out var`。
`tools/lint_cs5.py` 会在提交前拦下这类语法。

### 9.2 验证

```bash
dist_cs\HunanSampler.exe --selftest                            # 黄金数据对拍
python tools\test_engine.py --exe dist_cs\HunanSampler.exe     # 50 项协议测试
python tools\lint_cs5.py --all                                 # C# 5 语法守卫
```

`--selftest` 比对的是 Python 侧生成的期望值（`data/selftest.txt`）：
Zobrist 表首尾与 side、53 个局面的哈希与合法着列表、34 个局面的先验表计数。
不需要引擎，纯逻辑对拍，用来证明"移植没有走样"——尤其是 Zobrist：
MT19937 只要错一位，先验表就会**静默全部查不中**，不会报错。

### 9.3 目录

```
cs/
  Board.cs    棋盘：FEN/UCI/合法性/Zobrist（含 MT19937 移植）
  Engine.cs   Duffish3 封装：常驻进程 + 读线程 + 超时重拉 + MultiPV 解析
  Book.cs     先验表：排序键 + 偏移 + 平行数组，二分查找
  Params.cs   分桶参数（内置默认值，可被 data/params.json 覆盖）
  Sampler.cs  协议状态机 / 时间控制 / 重复禁令 / 历史续接
  Stdio.cs    stdin 编码嗅探 + stdout 严格协议流
  Win.cs      路径解析 + Job Object + 内置资源解包
  Util.cs     单调时钟 + 运行日志
  Program.cs  入口 / --version / --diag / --selftest
build_cs.bat  一键编译
tools/convert_book.py  先验表转二进制 + 生成黄金自检数据
tools/lint_cs5.py      C# 5 语法守卫
```

### 9.4 移植时顺带修掉的一个 bug

用独立实现（"走完之后枚举对方所有伪合法着，看能否吃到将"）对拍了 300 个局面 / 11,890 个合法着，
发现 `xq/board.py` 的 `attacked()` 里兵/卒攻击方向反了：红兵正将黑将时 `in_check` 返回 False。
后果是"合法着过滤"漏掉兵的将军，可能走出送将着。已在 main 上修正
（`python-runtime` 分支保留原行为，便于对照）。

---

## 10. 许可

本项目（采样器源码、拟合流程、文档）采用 **GNU General Public License v3.0**，全文见 `LICENSE`。

```
Copyright (C) 2026 lasting0001

This program is free software: you can redistribute it and/or modify
it under the terms of the GNU General Public License as published by
the Free Software Foundation, either version 3 of the License, or
(at your option) any later version.
```

选择 GPL-3.0 的原因：本引擎的核心依赖 `Duffish3`（[lxsgx23/Duffish](https://github.com/lxsgx23/Duffish)）
本身是 GPL-3.0。打包产物 `dist/HunanSampler.exe` 内嵌了它的二进制与 NNUE 权重，
按 GPL-3.0 分发组合作品时，整体必须以同一许可证发布，并提供对应源码：

- 本仓库源码：<https://github.com/lasting0001/xiangqi_hunan>
- Duffish3 源码：<https://github.com/lxsgx23/Duffish>

仓库本身**不含**任何第三方二进制（见 `.gitignore`），只有 Release 附件里才有打包好的 exe。

