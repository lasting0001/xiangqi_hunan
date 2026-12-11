// 标准输入输出的严格管理：协议流绝不能被调试信息污染，也绝不能因编码崩掉。
//
// 与 Python 版的对应关系（xq/uci_engine.py 的 setup_stdio / input_lines / out / log）：
//   * 输出固定 UTF-8 无 BOM，行尾统一 "\n"（GUI 解析器对 \r\n 容忍，但统一更省心）
//   * 输出失败（管道已断）立刻退出，由 Job Object 连带收掉引擎子进程
//   * 输入逐行嗅探：先按 UTF-8 严格解码，失败退到本机 ANSI（中文 Windows 是 GBK/936）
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

        public static void Out(string line)
        {
            try
            {
                if (stdout == null) stdout = Console.OpenStandardOutput();
                byte[] b = Utf8NoBom.GetBytes(line + "\n");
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
                byte[] b = Utf8NoBom.GetBytes(msg + "\n");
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
            try
            {
                return Utf8Strict.GetString(b);
            }
            catch (Exception)
            {
                return Fallback().GetString(b);
            }
        }
    }
}
