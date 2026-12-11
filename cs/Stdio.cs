// 标准输入输出的严格管理：协议流绝不能被调试信息污染，也绝不能因编码崩掉。
//
// 与 Python 版的对应关系（xq/uci_engine.py 的 setup_stdio / input_lines / out / log）：
//   * 输出固定 UTF-8 无 BOM，行尾一律 "\r\n"
//       —— 这一条是 v2.0.2 的关键修复。Python 的 sys.stdout 在 Windows 上是文本模式，
//          写 "\n" 会被翻译成 "\r\n"；C# 版直接写裸流字节，只有 "\n"。国产棋软里
//          不少是 Delphi/VC 手写管道读取，按 #13#10 切行，收到只有 "\n" 的流会认为
//          "一行都没结束"，于是 ucciok / readyok / bestmove 全都看不见，
//          最终报「引擎未在预期时间内响应」。CRLF 是唯一两头都能吃的行尾。
//   * 输出失败（管道已断）立刻退出，由 Job Object 连带收掉引擎子进程
//   * 输入逐行嗅探：先按 UTF-8 严格解码，失败退到本机 ANSI（中文 Windows 是 GBK/936）；
//     再剥掉 BOM 与 NUL（有的 GUI 会写 BOM，UTF-16LE 的纯 ASCII 命令剥完 NUL 也能用）
//   * 调试信息只走 stderr + 日志文件

using System;
using System.Collections.Generic;
using System.IO;
using System.Text;

namespace Hunan
{
    internal static class Stdio
    {
        private static readonly object Sync = new object();
        private static readonly UTF8Encoding Utf8NoBom = new UTF8Encoding(false);
        private static readonly UTF8Encoding Utf8Strict = new UTF8Encoding(false, true);
        private static Stream stdout;
        private static Encoding fallback;
        private static IEnumerator<string> lines;
        private static bool firstLineLogged;

        public static void Init()
        {
            // 控制台代码页为 65001 时，Console.InputEncoding 是"带 BOM 的 UTF-8"，
            // .NET 给子进程建 stdin 的 StreamWriter 会用它，可能把 EF BB BF 写进管道。
            // 引擎收到 BOM 开头的命令会当未知命令、永不回应。这里先钉死成无 BOM 版本。
            try
            {
                Console.InputEncoding = Utf8NoBom;
            }
            catch (Exception)
            {
            }
            try
            {
                stdout = Console.OpenStandardOutput();
            }
            catch (Exception)
            {
                stdout = null;
            }
        }

        /// <summary>协议流唯一出口。行尾固定 CRLF（见文件头说明，这是兼容性的底线）。</summary>
        public static void Out(string line)
        {
            try
            {
                if (stdout == null) stdout = Console.OpenStandardOutput();
                byte[] b = Utf8NoBom.GetBytes(line + "\r\n");
                lock (Sync)
                {
                    stdout.Write(b, 0, b.Length);
                    stdout.Flush();
                }
            }
            catch (Exception)
            {
                // GUI 已经关掉管道，直接安静退出（子进程由 Job 对象连带清理）
                Log.Write("stdout 管道已断，退出");
                Environment.Exit(0);
            }
            Log.Write("<< " + line);
        }

        public static void Err(string msg)
        {
            try
            {
                Stream s = Console.OpenStandardError();
                byte[] b = Utf8NoBom.GetBytes(msg + "\r\n");
                s.Write(b, 0, b.Length);
                s.Flush();
            }
            catch (Exception)
            {
            }
            Log.Write("!! " + msg);
        }

        public static bool TryReadLine(out string line)
        {
            if (lines == null) lines = Lines().GetEnumerator();
            try
            {
                if (lines.MoveNext())
                {
                    line = lines.Current;
                    return true;
                }
            }
            catch (Exception)
            {
            }
            line = null;
            return false;
        }

        private static Encoding Fallback()
        {
            if (fallback == null)
            {
                try
                {
                    fallback = Encoding.GetEncoding(936);   // 中文 Windows ANSI
                }
                catch (Exception)
                {
                    try
                    {
                        fallback = Encoding.GetEncoding(28591);  // latin-1
                    }
                    catch (Exception)
                    {
                        fallback = Encoding.UTF8;
                    }
                }
            }
            return fallback;
        }

        private static IEnumerable<string> Lines()
        {
            Stream s;
            try
            {
                s = Console.OpenStandardInput();
            }
            catch (Exception)
            {
                yield break;
            }

            byte[] buf = new byte[65536];
            MemoryStream cur = new MemoryStream(256);
            while (true)
            {
                int n;
                try
                {
                    n = s.Read(buf, 0, buf.Length);
                }
                catch (Exception)
                {
                    break;
                }
                if (n <= 0) break;
                for (int i = 0; i < n; i++)
                {
                    byte c = buf[i];
                    if (c == (byte)'\n')
                    {
                        yield return Decode(cur);
                        cur.SetLength(0);
                    }
                    else if (c == (byte)'\r')
                    {
                        // 忽略，行尾统一按 \n 切
                    }
                    else
                    {
                        cur.WriteByte(c);
                    }
                }
            }
            if (cur.Length > 0) yield return Decode(cur);
        }

        private static string Decode(MemoryStream ms)
        {
            byte[] b = ms.ToArray();
            if (b.Length == 0) return "";
            if (!firstLineLogged)
            {
                // 只记第一行原始字节：GUI 到底发的是 UTF-8 / GBK / UTF-16、有没有 BOM，
                // 看这一行 hex 就一清二楚（排查"引擎没反应"最快的证据）。
                firstLineLogged = true;
                Log.Write("stdin 首行 " + b.Length + " 字节 hex=" + Hex(b));
            }
            string s;
            try
            {
                s = Utf8Strict.GetString(b);
            }
            catch (Exception)
            {
                s = Fallback().GetString(b);
            }
            return Sanitize(s);
        }

        /// <summary>剥掉 BOM 与 NUL。UTF-16LE 的纯 ASCII 命令剥完 NUL 正好还原成原文。</summary>
        private static string Sanitize(string s)
        {
            if (s.IndexOf('\uFEFF') < 0 && s.IndexOf('\0') < 0) return s;
            StringBuilder sb = new StringBuilder(s.Length);
            for (int i = 0; i < s.Length; i++)
            {
                char c = s[i];
                if (c == '\0' || c == '\uFEFF') continue;
                sb.Append(c);
            }
            return sb.ToString();
        }

        private static string Hex(byte[] b)
        {
            int n = b.Length > 64 ? 64 : b.Length;
            StringBuilder sb = new StringBuilder(n * 2);
            for (int i = 0; i < n; i++) sb.Append(b[i].ToString("x2"));
            return sb.ToString();
        }
    }
}
