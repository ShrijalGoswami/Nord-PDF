// Nord PDF single-file launcher.
//
// NordPDF.exe = [this small launcher] [ZIP of the PyInstaller app folder] [32-byte trailer]
// trailer       = [8-byte little-endian ZIP length][16 ASCII chars version id = SHA-256 prefix][8 bytes "NORDPDF1"]
//
// First launch of a given build: verify the ZIP, unpack it (with a progress window) to
//   %LOCALAPPDATA%\NordPDF\app\<version id>
// Every launch: start NordPDF.exe from there. Unlike PyInstaller's --onefile mode, the
// ~400 MB app is unpacked once per version, not on every start.
// Built by packaging/pack_single_exe.py with the C# compiler that ships with Windows.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("Nord PDF")]
[assembly: AssemblyDescription("Nord PDF - PDF editing studio")]
[assembly: AssemblyProduct("Nord PDF")]
[assembly: AssemblyCompany("Nord PDF")]
[assembly: AssemblyVersion("1.4.1.0")]
[assembly: AssemblyFileVersion("1.4.1.0")]

static class Launcher
{
    const string Magic = "NORDPDF1";
    const int TrailerLength = 8 + 16 + 8;

    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    [DllImport("shell32.dll")] static extern void SHChangeNotify(int eventId, int flags, IntPtr item1, IntPtr item2);

    [STAThread]
    static int Main(string[] args)
    {
        try { SetProcessDPIAware(); } catch { }
        try
        {
            string self = Assembly.GetEntryAssembly().Location;
            if (args.Length == 1 && args[0] == "--unregister")
            {
                Unregister(self);
                MessageBox.Show("Nord PDF was removed from the Start menu, the \"Open with\" menu and Default apps.",
                                "Nord PDF", MessageBoxButtons.OK, MessageBoxIcon.Information);
                return 0;
            }
            Register(self);
            long start, length;
            string version;
            ReadTrailer(self, out start, out length, out version);

            string root = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "NordPDF", "app");
            string target = Path.Combine(root, version);
            string marker = Path.Combine(target, ".complete");
            if (!File.Exists(marker))
            {
                if (!Install(self, start, length, version, root, target)) return 1;
            }
            RemoveOldVersions(root, version); // every start: versions that were still running last time
            var psi = new ProcessStartInfo(Path.Combine(target, "NordPDF.exe"), JoinArgs(args))
            {
                WorkingDirectory = target,
                UseShellExecute = false,
            };
            Process.Start(psi);
            return 0;
        }
        catch (Exception e)
        {
            MessageBox.Show("Nord PDF could not start.\n\n" + e.Message, "Nord PDF", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    static void ReadTrailer(string path, out long start, out long length, out string version)
    {
        using (var fs = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read))
        {
            if (fs.Length < TrailerLength) throw new InvalidDataException("This copy of NordPDF.exe is incomplete.");
            var t = new byte[TrailerLength];
            fs.Seek(-TrailerLength, SeekOrigin.End);
            ReadExactly(fs, t, t.Length);
            if (Encoding.ASCII.GetString(t, 24, 8) != Magic)
                throw new InvalidDataException("This copy of NordPDF.exe is damaged (no application data found).");
            length = BitConverter.ToInt64(t, 0);
            version = Encoding.ASCII.GetString(t, 8, 16);
            start = fs.Length - TrailerLength - length;
            if (start <= 0 || length <= 0) throw new InvalidDataException("This copy of NordPDF.exe is damaged.");
        }
    }

    // ------------------------------------------------------------------ first-run install
    static bool Install(string self, long start, long length, string version, string root, string target)
    {
        string partial = target + ".partial";
        Exception error = null;
        bool ok = false;

        Application.EnableVisualStyles();
        var form = new Form
        {
            Text = "Nord PDF",
            FormBorderStyle = FormBorderStyle.FixedDialog,
            StartPosition = FormStartPosition.CenterScreen,
            ClientSize = new Size(460, 112),
            MaximizeBox = false,
            MinimizeBox = false,
            Font = new Font("Segoe UI", 9.5f),
        };
        try { form.Icon = Icon.ExtractAssociatedIcon(self); } catch { }
        var title = new Label { Text = "Setting up Nord PDF", Left = 18, Top = 14, Width = 420, Height = 24, Font = new Font("Segoe UI Semibold", 11f) };
        var info = new Label { Text = "Checking files…", Left = 18, Top = 42, Width = 420, Height = 20, ForeColor = Color.DimGray };
        var bar = new ProgressBar { Left = 18, Top = 70, Width = 424, Height = 18, Maximum = 1000 };
        form.Controls.AddRange(new Control[] { title, info, bar });

        int lastShown = -1;
        Action<string, int> report = (text, permille) =>
        {
            if (permille == lastShown && text == null) return;
            lastShown = permille;
            try
            {
                form.BeginInvoke((Action)(() =>
                {
                    if (text != null) info.Text = text;
                    bar.Value = Math.Max(0, Math.Min(1000, permille));
                }));
            }
            catch { /* window already closed */ }
        };

        form.Shown += (s, e) =>
        {
            var worker = new Thread(() =>
            {
                try
                {
                    if (Directory.Exists(partial)) Directory.Delete(partial, true);
                    if (Directory.Exists(target)) Directory.Delete(target, true); // incomplete earlier install
                    Verify(self, start, length, version, p => report(null, p / 5));            // 0-20 %
                    report("Unpacking (only on the first launch of this version)…", 200);
                    Extract(self, start, length, partial, p => report(null, 200 + p * 4 / 5)); // 20-100 %
                    File.WriteAllText(Path.Combine(partial, ".complete"), version);
                    Directory.Move(partial, target);
                    ok = true;
                }
                catch (Exception ex) { error = ex; }
                try { form.BeginInvoke((Action)(() => form.Close())); } catch { }
            });
            worker.IsBackground = true;
            worker.Start();
        };
        Application.Run(form);

        if (!ok)
        {
            if (error != null)
                MessageBox.Show("Nord PDF could not be set up.\n\n" + error.Message +
                                "\n\nCheck that there is about 500 MB of free disk space and try again.",
                                "Nord PDF", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return false; // closed by the user or failed; the .partial folder is cleaned up next time
        }
        return true;
    }

    static void Verify(string self, long start, long length, string version, Action<int> progress)
    {
        using (var fs = new FileStream(self, FileMode.Open, FileAccess.Read, FileShare.Read, 1 << 20))
        using (var sha = SHA256.Create())
        {
            fs.Seek(start, SeekOrigin.Begin);
            var buf = new byte[1 << 20];
            long left = length;
            while (left > 0)
            {
                int n = fs.Read(buf, 0, (int)Math.Min(buf.Length, left));
                if (n <= 0) throw new InvalidDataException("This copy of NordPDF.exe is incomplete.");
                sha.TransformBlock(buf, 0, n, null, 0);
                left -= n;
                progress((int)((length - left) * 1000 / length));
            }
            sha.TransformFinalBlock(buf, 0, 0);
            string hex = BitConverter.ToString(sha.Hash).Replace("-", "").ToLowerInvariant();
            if (!hex.StartsWith(version))
                throw new InvalidDataException("This copy of NordPDF.exe is damaged (checksum mismatch). Download or copy it again.");
        }
    }

    static void Extract(string self, long start, long length, string dir, Action<int> progress)
    {
        Directory.CreateDirectory(dir);
        string dirFull = Path.GetFullPath(dir) + Path.DirectorySeparatorChar;
        using (var fs = new FileStream(self, FileMode.Open, FileAccess.Read, FileShare.Read, 1 << 16))
        using (var zip = new ZipArchive(new SubStream(fs, start, length), ZipArchiveMode.Read))
        {
            long total = 0, done = 0;
            foreach (var en in zip.Entries) total += en.Length;
            var buf = new byte[1 << 18];
            foreach (var en in zip.Entries)
            {
                string dest = Path.GetFullPath(Path.Combine(dir, en.FullName.Replace('/', Path.DirectorySeparatorChar)));
                if (!dest.StartsWith(dirFull, StringComparison.OrdinalIgnoreCase))
                    throw new InvalidDataException("Unexpected path in application data: " + en.FullName);
                if (en.FullName.EndsWith("/")) { Directory.CreateDirectory(dest); continue; }
                Directory.CreateDirectory(Path.GetDirectoryName(dest));
                using (var src = en.Open())
                using (var dst = new FileStream(dest, FileMode.Create, FileAccess.Write, FileShare.None, 1 << 16))
                {
                    int n;
                    while ((n = src.Read(buf, 0, buf.Length)) > 0)
                    {
                        dst.Write(buf, 0, n);
                        done += n;
                        if (total > 0) progress((int)(done * 1000 / total));
                    }
                }
            }
        }
    }

    // Deletes other unpacked versions (~370 MB each). A version that is still running is skipped:
    // Windows refuses to rename a folder while files inside it are open, so renaming first is a
    // safe "is it in use?" test. Deleting in place could half-delete a running copy.
    static void RemoveOldVersions(string root, string keep)
    {
        try
        {
            foreach (var d in Directory.GetDirectories(root))
            {
                string name = Path.GetFileName(d);
                if (string.Equals(name, keep, StringComparison.OrdinalIgnoreCase)) continue;
                try
                {
                    string doomed = d;
                    if (!name.EndsWith(".old", StringComparison.OrdinalIgnoreCase))
                    {
                        doomed = d + ".old";
                        if (Directory.Exists(doomed)) Directory.Delete(doomed, true);
                        Directory.Move(d, doomed); // fails while that version is running
                    }
                    Directory.Delete(doomed, true);
                }
                catch { /* in use (or locked by antivirus): try again next start */ }
            }
        }
        catch { }
    }

    // ------------------------------------------------------------------ Windows integration (per user, HKCU)
    // Adds Nord PDF to "Open with" for .pdf and to Settings > Default apps. Windows does not let
    // programs make themselves the default handler; the user chooses that in Settings.
    const string ProgId = "NordPDF.Document";

    static void Register(string exe)
    {
        try
        {
            string cmd = "\"" + exe + "\" \"%1\"";
            string icon = "\"" + exe + "\",0";
            string app = @"Software\Classes\Applications\" + Path.GetFileName(exe);
            bool changed = false;
            changed |= Set(@"Software\Classes\" + ProgId, "", "PDF Document");
            changed |= Set(@"Software\Classes\" + ProgId, "FriendlyTypeName", "PDF Document (Nord PDF)");
            changed |= Set(@"Software\Classes\" + ProgId + @"\DefaultIcon", "", icon);
            changed |= Set(@"Software\Classes\" + ProgId + @"\shell\open\command", "", cmd);
            changed |= Set(@"Software\Classes\.pdf\OpenWithProgids", ProgId, "");
            changed |= Set(app, "FriendlyAppName", "Nord PDF");
            changed |= Set(app + @"\DefaultIcon", "", icon);
            changed |= Set(app + @"\shell\open\command", "", cmd);
            changed |= Set(app + @"\SupportedTypes", ".pdf", "");
            changed |= Set(@"Software\NordPDF\Capabilities", "ApplicationName", "Nord PDF");
            changed |= Set(@"Software\NordPDF\Capabilities", "ApplicationDescription", "Edit, convert, OCR, sign and protect PDF files");
            changed |= Set(@"Software\NordPDF\Capabilities", "ApplicationIcon", icon);
            changed |= Set(@"Software\NordPDF\Capabilities\FileAssociations", ".pdf", ProgId);
            changed |= Set(@"Software\RegisteredApplications", "NordPDF", @"Software\NordPDF\Capabilities");
            if (changed) SHChangeNotify(0x08000000, 0, IntPtr.Zero, IntPtr.Zero); // SHCNE_ASSOCCHANGED
        }
        catch { /* a convenience only: never block start-up */ }
        if (!IsTemporary(exe)) EnsureShortcut(exe, StartMenuShortcut());
    }

    // Start menu shortcut. Windows Search (typing "Nord PDF" on the taskbar) and the Start menu's
    // app list only know apps through their shortcuts, and a portable exe has none. Per user, no
    // admin rights; re-pointed when the exe is moved.
    static string StartMenuShortcut()
    {
        return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), "Nord PDF.lnk");
    }

    // Run straight from a ZIP (or a browser's temp folder): that copy disappears, so don't point a shortcut at it.
    static bool IsTemporary(string exe)
    {
        string temp = Path.GetFullPath(Path.GetTempPath()).TrimEnd('\\') + "\\";
        return Path.GetFullPath(exe).StartsWith(temp, StringComparison.OrdinalIgnoreCase);
    }

    static void EnsureShortcut(string exe, string lnk)
    {
        object shell = null, sc = null;
        try
        {
            Type t = Type.GetTypeFromProgID("WScript.Shell");
            if (t == null) return;
            shell = Activator.CreateInstance(t);
            sc = t.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, shell, new object[] { lnk });
            Type st = sc.GetType();
            if (File.Exists(lnk) && string.Equals(st.InvokeMember("TargetPath", BindingFlags.GetProperty, null, sc, null) as string,
                                                  exe, StringComparison.OrdinalIgnoreCase)) return;
            st.InvokeMember("TargetPath", BindingFlags.SetProperty, null, sc, new object[] { exe });
            st.InvokeMember("WorkingDirectory", BindingFlags.SetProperty, null, sc, new object[] { Path.GetDirectoryName(exe) });
            st.InvokeMember("IconLocation", BindingFlags.SetProperty, null, sc, new object[] { exe + ",0" });
            st.InvokeMember("Description", BindingFlags.SetProperty, null, sc, new object[] { "Edit, convert, OCR, sign and protect PDF files" });
            Directory.CreateDirectory(Path.GetDirectoryName(lnk));
            st.InvokeMember("Save", BindingFlags.InvokeMethod, null, sc, null);
        }
        catch { /* a convenience only: never block start-up */ }
        finally
        {
            if (sc != null) Marshal.FinalReleaseComObject(sc);
            if (shell != null) Marshal.FinalReleaseComObject(shell);
        }
    }

    static bool Set(string key, string name, string value)
    {
        using (var k = Microsoft.Win32.Registry.CurrentUser.CreateSubKey(key))
        {
            if (k == null) return false;
            if (string.Equals(k.GetValue(name) as string, value, StringComparison.Ordinal)) return false;
            k.SetValue(name, value);
            return true;
        }
    }

    static void Unregister(string exe)
    {
        var hkcu = Microsoft.Win32.Registry.CurrentUser;
        foreach (var key in new[] { @"Software\Classes\" + ProgId, @"Software\Classes\Applications\" + Path.GetFileName(exe), @"Software\NordPDF" })
        {
            try { hkcu.DeleteSubKeyTree(key, false); } catch { }
        }
        try { using (var k = hkcu.OpenSubKey(@"Software\Classes\.pdf\OpenWithProgids", true)) { if (k != null) k.DeleteValue(ProgId, false); } } catch { }
        try { using (var k = hkcu.OpenSubKey(@"Software\RegisteredApplications", true)) { if (k != null) k.DeleteValue("NordPDF", false); } } catch { }
        try { File.Delete(StartMenuShortcut()); } catch { }
        SHChangeNotify(0x08000000, 0, IntPtr.Zero, IntPtr.Zero);
    }

    static string JoinArgs(string[] args)
    {
        var sb = new StringBuilder();
        foreach (var a in args)
        {
            if (sb.Length > 0) sb.Append(' ');
            sb.Append('"').Append(a.Replace("\"", "\\\"")).Append('"');
        }
        return sb.ToString();
    }

    static void ReadExactly(Stream s, byte[] buf, int count)
    {
        int read = 0;
        while (read < count)
        {
            int n = s.Read(buf, read, count - read);
            if (n <= 0) throw new EndOfStreamException();
            read += n;
        }
    }
}

/// <summary>Read-only window [start, start+length) of another stream, so ZipArchive sees only the ZIP.</summary>
sealed class SubStream : Stream
{
    readonly Stream inner;
    readonly long start, length;
    long pos;

    public SubStream(Stream inner, long start, long length) { this.inner = inner; this.start = start; this.length = length; }
    public override bool CanRead { get { return true; } }
    public override bool CanSeek { get { return true; } }
    public override bool CanWrite { get { return false; } }
    public override long Length { get { return length; } }
    public override long Position { get { return pos; } set { pos = value; } }
    public override void Flush() { }
    public override int Read(byte[] buffer, int offset, int count)
    {
        if (pos >= length) return 0;
        inner.Position = start + pos;
        int n = inner.Read(buffer, offset, (int)Math.Min(count, length - pos));
        pos += n;
        return n;
    }
    public override long Seek(long offset, SeekOrigin origin)
    {
        if (origin == SeekOrigin.Begin) pos = offset;
        else if (origin == SeekOrigin.Current) pos += offset;
        else pos = length + offset;
        return pos;
    }
    public override void SetLength(long value) { throw new NotSupportedException(); }
    public override void Write(byte[] buffer, int offset, int count) { throw new NotSupportedException(); }
}
