using System;
using System.IO;
using System.Diagnostics;
using System.Windows.Forms;
using System.Reflection;
using System.IO.Compression;
using System.Drawing;
using System.Threading;
using System.Linq;

class Start {
    static string home = AppDomain.CurrentDomain.BaseDirectory;
    static int Run(string dir, string args, bool wait) {
        var info = new ProcessStartInfo(Path.Combine(dir, @"runtime\pythonw.exe"), args);
        info.WorkingDirectory = dir;
        info.UseShellExecute = false;
        info.EnvironmentVariables["PATH"] = Path.Combine(dir,"node") + ";" + Environment.GetEnvironmentVariable("PATH");
        using (var p = Process.Start(info)) {
            if (!wait) return 0;
            p.WaitForExit();
            return p.ExitCode;
        }
    }

    const string uninstallKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\YassnoOverlay";
    static int Uninstall(string[] args) {
        string dest = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"Programs","Yassno Overlay");
        string target = Path.Combine(dest,"Yassno.exe");
        string manifest = Path.Combine(dest,".yassno-installed");
        if (!File.Exists(manifest)) throw new Exception("Установка не найдена.");
        if (args[0]=="--uninstall") {
            if (MessageBox.Show("Удалить Yassno Overlay? Настройки, заезды, голоса и плагин игры останутся.",
                "Yassno Overlay",MessageBoxButtons.YesNo, MessageBoxIcon.Question)!=DialogResult.Yes) return 0;
            string copy = Path.Combine(Path.GetTempPath(),"Yassno-remove-"+Guid.NewGuid().ToString("N")+".exe");
            File.Copy(Assembly.GetExecutingAssembly().Location,copy);
            Process.Start(copy,"--remove-files "+Process.GetCurrentProcess().Id);
            return 0;
        }
        try {Process.GetProcessById(int.Parse(args[1])).WaitForExit(3000);} catch(ArgumentException) {}
        var parser = new System.Web.Script.Serialization.JavaScriptSerializer();
        var list = parser.Deserialize<Install>(File.ReadAllText(manifest));
        var files = list.files.Select(n=>Path.GetFullPath(Path.Combine(dest,n))).ToList();
        var folders = new System.Collections.Generic.HashSet<string>();
        foreach (var f in files) {
            if(!f.StartsWith(dest+@"\",StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException();
            for (var d=new DirectoryInfo(Path.GetDirectoryName(f));d!=null && d.FullName.Length>=dest.Length;d=d.Parent) {
                if(d.Exists && (d.Attributes & FileAttributes.ReparsePoint)!=0) throw new InvalidDataException();
                folders.Add(d.FullName);
            }
            if(File.Exists(f)) using(File.Open(f,FileMode.Open,FileAccess.Read,FileShare.None)) {}
        }
        dynamic shell=Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        foreach(var folder in new[]{Environment.SpecialFolder.DesktopDirectory,Environment.SpecialFolder.Programs})
            foreach(var name in new[]{"Yassno Overlay.lnk","Yassno Overlay (EXE).lnk"}) {
                var link=Path.Combine(Environment.GetFolderPath(folder),name);
                if(File.Exists(link) && String.Equals((string)shell.CreateShortcut(link).TargetPath,target,StringComparison.OrdinalIgnoreCase)) File.Delete(link);
            }
        using(var run=Microsoft.Win32.Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Run",true)) {
            if(run!=null && Convert.ToString(run.GetValue("YassnoOverlayLauncher")).IndexOf(dest+@"\",StringComparison.OrdinalIgnoreCase)>=0)
                run.DeleteValue("YassnoOverlayLauncher",false);
        }
        foreach(var f in files.OrderBy(f=>f==target)) File.Delete(f);
        File.Delete(manifest);
        foreach (var folder in folders.OrderByDescending(s=>s.Length)) {
            if (Directory.Exists(folder) && !Directory.EnumerateFileSystemEntries(folder).Any()) Directory.Delete(folder);
        }
        Microsoft.Win32.Registry.CurrentUser.DeleteSubKey(uninstallKey,false);
        MessageBox.Show("Лаунчер удалён. Личные данные сохранены.","Yassno Overlay");
        return 0;
    }
    public class Install { public string[] files {get;set;} }

    [STAThread] static int Main(string[] args) {
        try {
#if SETUP
            string dir = Path.Combine(Path.GetTempPath(), "Yassno-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(dir);
            try {
                using (var form = new Form())
                using (var input = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload"))
                using (var zip = new ZipArchive(input,ZipArchiveMode.Read)) {
                    form.Text = "Yassno Overlay";
                    form.StartPosition = FormStartPosition.CenterScreen;
                    form.ClientSize = new Size(420,85);
                    form.FormBorderStyle = FormBorderStyle.FixedDialog;
                    form.ControlBox = false;
                    form.BackColor = Color.FromArgb(22,28,37);
                    form.ForeColor = Color.White;
                    form.Controls.Add(new Label {Left=20,Top=17,AutoSize=true,Text="Подготовка установки…",Font=new Font("Segoe UI",11)});
                    var bar = new ProgressBar {Left=20,Top=53,Width=380,Height=10,Maximum=zip.Entries.Count};
                    form.Controls.Add(bar);
                    if (args.Length==0) form.Show();
                    int i=0;
                    foreach (var e in zip.Entries) {
                        var path=Path.GetFullPath(Path.Combine(dir,e.FullName));
                        if (!path.StartsWith(dir+@"\",StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException();
                        Directory.CreateDirectory(Path.GetDirectoryName(path));
                        e.ExtractToFile(path);
                        if (++i%24==0) {bar.Value=i; Application.DoEvents();}
                    }
                }
                bool test = args.Length==1 && args[0]=="--self-test";
                int rc=Run(dir, "setup_ui.py"+(test?" --self-test":""),true);
                if (rc!=0 && !test) throw new Exception("Ошибка установки. Код " + rc);
                return rc;
            } finally {try {Directory.Delete(dir,true);} catch (IOException) {}}
#else
            if(args.Length>0 && (args[0]=="--uninstall" || args[0]=="--remove-files")) return Uninstall(args);
            return Run(home, "-B yassno_launcher.py" + (args.Contains("--lts")?" --lts":"") + (args.Contains("--minimized")?" --minimized":""),false);
#endif
        } catch(Exception e) {
            if (!args.Contains("--self-test")) MessageBox.Show(e.Message,"Yassno Overlay",MessageBoxButtons.OK,MessageBoxIcon.Error);
            return 1;
        }
    }
}
