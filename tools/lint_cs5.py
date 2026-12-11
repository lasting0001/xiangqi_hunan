#!/usr/bin/env python
"""C# 5 语法守卫。

系统自带的 csc.exe（.NET Framework 4.x 的 v4.0.30319）只支持到 C# 5，
而绝大多数手写/生成的 C# 代码会不自觉用上 C# 6+ 语法，在真机上编译才报错。
这个脚本在提交前把这类问题拦下来。

用法：
    python tools/lint_cs5.py            # 扫 cs/*.cs
    python tools/lint_cs5.py --all      # 顺带检查括号配平与文件编码
"""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "cs"

# (正则, 说明, 建议写法)
RULES = [
    (r'\$@?"', "字符串插值（C# 6）", '用 "..." + x + "..." 拼接'),
    (r'\?\.', "null 条件运算符 ?.（C# 6）", "先判 null 再访问"),
    (r'\?\[', "null 条件索引 ?[（C# 6）", "先判 null 再索引"),
    (r'\bnameof\s*\(', "nameof（C# 6）", "写字面量字符串"),
    (r'\busing\s+static\b', "using static（C# 6）", "写全限定名"),
    (r'\bout\s+var\b', "out var（C# 7）", "先声明再 out"),
    (r'\bdefault\b(?!\s*[\(\w])', "default 字面量（C# 7.1）", "写 default(T)"),
    (r'(?<![\w.])\d[\d]*_\d', "数字分隔符 _（C# 7）", "写 1000000"),
    (r'#nullable\b', "#nullable（C# 8）", "删掉"),
    (r'\{[^{}]*\bget;\s*set;[^{}]*\}\s*=', "自动属性初始化器（C# 6）", "在构造函数里赋值"),
    (r'\)\s*=>', "表达式体成员（C# 6）", "写完整方法体"),
    (r'\bValueTuple\b', "ValueTuple（C# 7）", "用自定义类或 out 参数"),
    (r'\(\s*\w+\s*,\s*\w+\s*\)\s*=\s*[^=]', "元组解构（C# 7）", "分开赋值"),
    (r'\bis\s+[A-Za-z_][\w.<>\[\]]*\s+[a-z_]\w*\s*(?=[)&|;])', "模式匹配 is T x（C# 7）", "用 as + null 判断"),
    (r'\bthrow\s+new\s+\w+\s*\(\s*\)\s*=>', "throw 表达式（C# 7）", "写完整 throw 语句"),
]


def strip_code(line, in_block):
    """去掉行内注释与字符串内容，避免误报（粗略但足够用）。"""
    out = []
    i = 0
    n = len(line)
    in_str = False
    in_chr = False
    while i < n:
        if in_block:
            j = line.find("*/", i)
            if j < 0:
                return "".join(out), True
            i = j + 2
            in_block = False
            continue
        c = line[i]
        if in_str:
            if c == "\\":
                i += 2
                continue
            if c == '"':
                in_str = False
            i += 1
            continue
        if in_chr:
            if c == "\\":
                i += 2
                continue
            if c == "'":
                in_chr = False
            i += 1
            continue
        if c == "/" and i + 1 < n and line[i + 1] == "/":
            break
        if c == "/" and i + 1 < n and line[i + 1] == "*":
            in_block = True
            i += 2
            continue
        if c == '"':
            in_str = True
            i += 1
            continue
        if c == "'":
            in_chr = True
            i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out), in_block


def check_file(path, check_balance):
    problems = []
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        problems.append((1, "文件带 UTF-8 BOM", "csc 用 /codepage:65001，BOM 多余且会干扰 diff"))
    text = raw.decode("utf-8")
    lines = text.split("\n")

    in_block = False
    depth = 0
    for no, line in enumerate(lines, 1):
        code, in_block = strip_code(line, in_block)
        for pattern, desc, advice in RULES:
            m = re.search(pattern, code)
            if m:
                problems.append((no, "C# 6+ 语法：" + desc, advice + "（命中 %r）" % m.group(0)))
        if check_balance:
            depth += code.count("{") - code.count("}")
            if depth < 0:
                problems.append((no, "花括号提前闭合", "检查方法体"))
                depth = 0
    if check_balance and depth != 0:
        problems.append((len(lines), "花括号未配平（差 %d）" % depth, "检查文件末尾"))
    return problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true", help="同时检查括号配平")
    args = ap.parse_args()

    files = sorted(SRC.glob("*.cs"))
    if not files:
        print("没有找到 cs/*.cs")
        return 1

    total = 0
    for f in files:
        probs = check_file(f, args.all)
        for no, desc, advice in probs:
            print("%s:%d  %s  ->  %s" % (f.relative_to(ROOT), no, desc, advice))
        total += len(probs)

    print("-" * 60)
    print("扫描 %d 个文件，问题 %d 处" % (len(files), total))
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
