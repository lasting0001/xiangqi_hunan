// 运行时路径解析 + Job Object（子进程随父进程一起结束）。
// 对应 xq/paths.py 与 xq/winjob.py。
//
// 查找优先级（先命中先用）：
//   1. 环境变量 XIANGQI_ENGINE_EXE / XIANGQI_ENGINE_DIR / XIANGQI_DATA_DIR
//   2. exe 同级目录 —— 想换引擎/换先验表，直接改这里，不必重新编译
//        <exe>/engine/、<exe>/引擎/Duffish3/、<exe>/引擎/
//   3. 打包内置资源（/resource: 嵌进来的引擎），首次运行解到 %LOCALAPPDATA% 缓存
//
// 与 Python 版的差异：C# 版没有 PyInstaller 的"引导进程 + 真身进程"两段式，
// 所以不需要 xq/watchdog.py 的父进程看门狗；子进程回收靠 Job Object 就够了。

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;

namespace Hunan
{
    internal static class Win
    {
        public const string EngineExeName = "Duffish3_bmi2.exe";
        public static readonly string[] EngineDirNames = new string[] { "引擎/Duffish3", "引擎", "engine" };

        // ---------------- 路径 ----------------
        public static string ExePath()
        {
            try
            {
                return Path.GetFullPath(Assembly.GetExecutingAssembly().Location);
            }
            catch (Exception)
            {
                return Process.GetCurrentProcess().MainModule.FileName;
            }
        }

        /// <summary>exe 所在目录；拿不到时退回当前工作目录。</summary>
        public static string AppDir()
        {
            try
            {
                string p = Path.GetDirectoryName(ExePath());
                if (!string.IsNullOrEmpty(p)) return p;
            }
            catch (Exception)
            {
            }
            return Environment.CurrentDirectory;
        }

        private static bool HasParams(string dir)
        {
            try
            {
                return Directory.Exists(dir) && File.Exists(Path.Combine(dir, "params.json"));
            }
            catch (Exception)
            {
                return false;
            }
        }

        private static bool HasExe(string dir)
        {
            try
            {
                if (!Directory.Exists(dir)) return false;
                return Directory.GetFiles(dir, "*.exe").Length > 0;
            }
            catch (Exception)
            {
                return false;
            }
        }

        /// <summary>data/：含 params.json 的目录；都没有时退回 exe 同级（便于报错提示）。</summary>
        public static string DataDir()
        {
            string env = Environment.GetEnvironmentVariable("XIANGQI_DATA_DIR");
            if (!string.IsNullOrEmpty(env) && HasParams(env)) return env;
            string app = AppDir();
            string cand = Path.Combine(app, "data");
            if (HasParams(cand)) return cand;
            return cand;
        }

        public static string EngineDir()
        {
            string env = Environment.GetEnvironmentVariable("XIANGQI_ENGINE_DIR");
            if (!string.IsNullOrEmpty(env) && HasExe(env)) return env;

            // 先看 exe 同级，再逐级向上找两级：这样 dist_cs\HunanSampler.exe 也能
            // 命中仓库根的 引擎\Duffish3\，本地测试不必额外设环境变量。
            // 发布版把 engine\ 放在 exe 同级，第一轮就命中，不会往上找。
            string dir = AppDir();
            for (int up = 0; up < 3 && !string.IsNullOrEmpty(dir); up++)
            {
                for (int i = 0; i < EngineDirNames.Length; i++)
                {
                    string cand = Path.Combine(dir, EngineDirNames[i].Replace('/', Path.DirectorySeparatorChar));
                    if (HasExe(cand)) return cand;
                }
                DirectoryInfo parent = Directory.GetParent(dir);
                if (parent == null) break;
                dir = parent.FullName;
            }
            return null;
        }

        /// <summary>引擎可执行文件全路径；找不到返回 null。</summary>
        public static string EngineExe()
        {
            string env = Environment.GetEnvironmentVariable("XIANGQI_ENGINE_EXE");
            if (!string.IsNullOrEmpty(env) && File.Exists(env)) return env;

            string dir = EngineDir();
            if (dir != null)
            {
                string preferred = Path.Combine(dir, EngineExeName);
                if (File.Exists(preferred)) return preferred;
                string alt = Path.Combine(dir, "Duffish3.exe");
                if (File.Exists(alt)) return alt;
                try
                {
                    string[] exes = Directory.GetFiles(dir, "*.exe");
                    Array.Sort(exes, StringComparer.OrdinalIgnoreCase);
                    if (exes.Length > 0) return exes[0];
                }
                catch (Exception)
                {
                }
            }

            // 内置资源（/resource: 打进来的引擎）：解到 %LOCALAPPDATA% 缓存后使用
            return ExtractEmbeddedEngine();
        }

        /// <summary>只报告引擎位置，不触发内置资源解包（写日志头用，避免拖慢握手）。</summary>
        public static string EngineHint()
        {
            string env = Environment.GetEnvironmentVariable("XIANGQI_ENGINE_EXE");
            if (!string.IsNullOrEmpty(env) && File.Exists(env)) return env;
            string dir = EngineDir();
            if (dir != null) return dir;
            return HasResource("Duffish3_bmi2.exe") ? "embedded（首次运行解包到 %LOCALAPPDATA%）" : "(未找到)";
        }

        // ---------------- 内置资源 ----------------
        public static Assembly Self()
        {
            return Assembly.GetExecutingAssembly();
        }

        public static bool HasResource(string name)
        {
            try
            {
                string[] names = Self().GetManifestResourceNames();
                for (int i = 0; i < names.Length; i++)
                {
                    if (names[i] == name || names[i].EndsWith("." + name, StringComparison.OrdinalIgnoreCase))
                    {
                        return true;
                    }
                }
            }
            catch (Exception)
            {
            }
            return false;
        }

        public static Stream OpenResource(string name)
        {
            string[] names = Self().GetManifestResourceNames();
            for (int i = 0; i < names.Length; i++)
            {
                if (names[i] == name || names[i].EndsWith("." + name, StringComparison.OrdinalIgnoreCase))
                {
                    return Self().GetManifestResourceStream(names[i]);
                }
            }
            return null;
        }

        /// <summary>把内置资源解到缓存目录；已存在且大小一致就直接复用。</summary>
        public static string ExtractResource(string resName, string fileName)
        {
            try
            {
                Stream src = OpenResource(resName);
                if (src == null) return null;
                using (src)
                {
                    string dir = Path.Combine(
                        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                        "HunanSampler",
                        "engine-" + src.Length.ToString("x"));
                    string dest = Path.Combine(dir, fileName);
                    if (File.Exists(dest))
                    {
                        FileInfo fi = new FileInfo(dest);
                        if (fi.Length == src.Length) return dest;
                    }
                    Directory.CreateDirectory(dir);
                    string tmp = dest + ".tmp" + Environment.TickCount.ToString();
                    using (FileStream fs = new FileStream(tmp, FileMode.Create, FileAccess.Write))
                    {
                        byte[] buf = new byte[81920];
                        int n;
                        while ((n = src.Read(buf, 0, buf.Length)) > 0) fs.Write(buf, 0, n);
                    }
                    if (File.Exists(dest)) File.Delete(dest);
                    File.Move(tmp, dest);
                    return dest;
                }
            }
            catch (Exception)
            {
                return null;
            }
        }

        private static string ExtractEmbeddedEngine()
        {
            if (!HasResource("Duffish3_bmi2.exe")) return null;
            string exe = ExtractResource("Duffish3_bmi2.exe", "Duffish3_bmi2.exe");
            if (exe == null) return null;
            // NNUE 权重与引擎同目录，引擎自己会按相对路径找
            ExtractResource("xiangqi-agg20260512.nnue", "xiangqi-agg20260512.nnue");
            return exe;
        }

        // ---------------- Job Object ----------------
        private const int JobObjectExtendedLimitInformation = 9;
        private const uint JobObjectLimitKillOnJobClose = 0x2000;
        private const uint ProcessSetQuota = 0x0100;
        private const uint ProcessTerminate = 0x0001;

        [StructLayout(LayoutKind.Sequential)]
        private struct IoCounters
        {
            public ulong ReadOperationCount;
            public ulong WriteOperationCount;
            public ulong OtherOperationCount;
            public ulong ReadTransferCount;
            public ulong WriteTransferCount;
            public ulong OtherTransferCount;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct BasicLimitInformation
        {
            public long PerProcessUserTimeLimit;
            public long PerJobUserTimeLimit;
            public uint LimitFlags;
            public UIntPtr MinimumWorkingSetSize;
            public UIntPtr MaximumWorkingSetSize;
            public uint ActiveProcessLimit;
            public UIntPtr Affinity;
            public uint PriorityClass;
            public uint SchedulingClass;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct ExtendedLimitInformation
        {
            public BasicLimitInformation BasicLimitInformation;
            public IoCounters IoInfo;
            public UIntPtr ProcessMemoryLimit;
            public UIntPtr JobMemoryLimit;
            public UIntPtr PeakProcessMemoryUsed;
            public UIntPtr PeakJobMemoryUsed;
        }

        [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
        private static extern IntPtr CreateJobObjectW(IntPtr attrs, string name);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool SetInformationJobObject(IntPtr job, int infoClass, IntPtr info, uint len);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern IntPtr OpenProcess(uint access, bool inherit, int pid);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool CloseHandle(IntPtr handle);

        private static IntPtr jobHandle = IntPtr.Zero;
        private static bool jobFailed;

        private static IntPtr EnsureJob()
        {
            if (jobHandle != IntPtr.Zero) return jobHandle;
            if (jobFailed) return IntPtr.Zero;
            try
            {
                IntPtr job = CreateJobObjectW(IntPtr.Zero, null);
                if (job == IntPtr.Zero) throw new InvalidOperationException("CreateJobObject failed");

                ExtendedLimitInformation info = new ExtendedLimitInformation();
                info.BasicLimitInformation.LimitFlags = JobObjectLimitKillOnJobClose;
                int size = Marshal.SizeOf(typeof(ExtendedLimitInformation));
                IntPtr buf = Marshal.AllocHGlobal(size);
                try
                {
                    Marshal.StructureToPtr((object)info, buf, false);
                    if (!SetInformationJobObject(job, JobObjectExtendedLimitInformation, buf, (uint)size))
                    {
                        throw new InvalidOperationException("SetInformationJobObject failed");
                    }
                }
                finally
                {
                    Marshal.FreeHGlobal(buf);
                }
                jobHandle = job;
            }
            catch (Exception)
            {
                jobFailed = true;
                jobHandle = IntPtr.Zero;
            }
            return jobHandle;
        }

        /// <summary>把子进程挂进带 KILL_ON_JOB_CLOSE 的 Job，父进程一死就连带清理。</summary>
        public static bool AttachToJob(Process p)
        {
            IntPtr job = EnsureJob();
            if (job == IntPtr.Zero || p == null) return false;
            try
            {
                IntPtr h = OpenProcess(ProcessSetQuota | ProcessTerminate, false, p.Id);
                if (h == IntPtr.Zero) return false;
                try
                {
                    return AssignProcessToJobObject(job, h);
                }
                finally
                {
                    CloseHandle(h);
                }
            }
            catch (Exception)
            {
                return false;
            }
        }
    }
}
