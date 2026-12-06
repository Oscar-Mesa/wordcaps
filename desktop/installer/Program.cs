using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Threading.Tasks;
using System.Windows.Forms;

internal static class Installer
{
    private static readonly Assembly Payload = Assembly.GetExecutingAssembly();

    [STAThread]
    private static int Main(string[] arguments)
    {
        if (!Environment.Is64BitOperatingSystem)
        {
            MessageBox.Show("Wordcaps requires 64-bit Windows.", "Wordcaps Setup");
            return 1;
        }

        string defaultDirectory = Path.Combine(
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
            "Programs", "Wordcaps Desktop");
        if (Array.IndexOf(arguments, "--quiet") >= 0)
        {
            try
            {
                Install(Environment.GetEnvironmentVariable("WORDCAPS_INSTALL_DIR")
                    ?? defaultDirectory, delegate { });
                return 0;
            }
            catch (Exception error)
            {
                File.AppendAllText(LogPath(), Environment.NewLine + error + Environment.NewLine);
                return 1;
            }
        }

        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        Application.Run(new SetupWindow(defaultDirectory));
        return 0;
    }

    private static string LogPath()
    {
        return Environment.GetEnvironmentVariable("WORDCAPS_INSTALL_LOG")
            ?? Path.Combine(Path.GetTempPath(), "Wordcaps-Setup.log");
    }

    private static string Install(string directory, Action<string> progress)
    {
        directory = Path.GetFullPath(directory);
        string staging = Path.Combine(Path.GetTempPath(), "Wordcaps-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(staging);
        try
        {
            string version;
            using (StreamReader reader = new StreamReader(Payload.GetManifestResourceStream("version")))
                version = reader.ReadToEnd().Trim();

            using (Stream stream = Payload.GetManifestResourceStream("payload"))
            using (ZipArchive archive = new ZipArchive(stream))
                archive.ExtractToDirectory(staging);

            string script = Path.Combine(staging, "desktop", "installer", "Install-Desktop.ps1");
            string powershell = Path.Combine(Environment.SystemDirectory, "WindowsPowerShell",
                "v1.0", "powershell.exe");
            ProcessStartInfo start = new ProcessStartInfo(powershell,
                "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "
                + Argument(script) + " -Destination " + Argument(directory)
                + " -Version " + Argument(version));
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            start.RedirectStandardOutput = true;
            start.RedirectStandardError = true;

            using (StreamWriter log = new StreamWriter(LogPath(), false))
            using (Process process = new Process())
            {
                log.AutoFlush = true;
                process.StartInfo = start;
                process.OutputDataReceived += delegate(object sender, DataReceivedEventArgs args)
                {
                    if (args.Data == null) return;
                    lock (log) log.WriteLine(args.Data);
                    if (args.Data.EndsWith("...")) progress(args.Data);
                };
                process.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs args)
                {
                    if (args.Data != null)
                        lock (log) log.WriteLine(args.Data);
                };
                process.Start();
                process.BeginOutputReadLine();
                process.BeginErrorReadLine();
                process.WaitForExit();
                if (process.ExitCode != 0)
                    throw new InvalidOperationException("Setup failed. See " + LogPath() + ".");
            }
            string launcher = Path.Combine(directory, version, "desktop", "Wordcaps.exe");
            if (!File.Exists(launcher))
                throw new FileNotFoundException("The installed launcher is missing.", launcher);
            return launcher;
        }
        finally
        {
            try { Directory.Delete(staging, true); }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
    }

    private static string Argument(string path)
    {
        int trailing = path.Length - path.TrimEnd('\\').Length;
        return "\"" + path + new string('\\', trailing) + "\"";
    }

    private sealed class SetupWindow : Form
    {
        private readonly TextBox destination = new TextBox();
        private readonly Button browse = new Button();
        private readonly Button install = new Button();
        private readonly ProgressBar progress = new ProgressBar();
        private readonly Label status = new Label();
        private bool running;
        private string installed;

        public SetupWindow(string defaultDirectory)
        {
            Text = "Wordcaps Setup";
            ClientSize = new Size(570, 230);
            Font = new Font("Segoe UI", 10);
            FormBorderStyle = FormBorderStyle.FixedDialog;
            StartPosition = FormStartPosition.CenterScreen;
            MaximizeBox = false;
            MinimizeBox = false;
            Controls.Add(new Label {
                Text = "Install Wordcaps Desktop", Font = new Font("Segoe UI", 17, FontStyle.Bold),
                Location = new Point(24, 18), AutoSize = true
            });
            Controls.Add(new Label {
                Text = "Choose the drive and folder for the editor and its dependencies.",
                Location = new Point(25, 57), AutoSize = true
            });
            destination.SetBounds(28, 93, 410, 32);
            destination.Text = defaultDirectory;
            Controls.Add(destination);
            browse.SetBounds(448, 91, 93, 30);
            browse.Text = "Browse...";
            browse.Click += Browse;
            Controls.Add(browse);
            status.SetBounds(25, 137, 517, 24);
            status.Text = "Internet is required for the first installation.";
            Controls.Add(status);
            progress.SetBounds(28, 166, 371, 10);
            progress.Style = ProgressBarStyle.Marquee;
            progress.Visible = false;
            Controls.Add(progress);
            install.SetBounds(423, 181, 118, 32);
            install.Text = "Install";
            install.Click += StartInstall;
            AcceptButton = install;
            Controls.Add(install);
            FormClosing += delegate(object sender, FormClosingEventArgs args) { args.Cancel = running; };
        }

        private void Browse(object sender, EventArgs args)
        {
            using (FolderBrowserDialog dialog = new FolderBrowserDialog())
            {
                dialog.Description = "Choose a drive or folder. Setup creates a Wordcaps Desktop folder.";
                if (Directory.Exists(destination.Text)) dialog.SelectedPath = destination.Text;
                if (dialog.ShowDialog(this) == DialogResult.OK)
                {
                    string parent = dialog.SelectedPath;
                    destination.Text = string.Equals(Path.GetFileName(parent), "Wordcaps Desktop",
                        StringComparison.OrdinalIgnoreCase)
                        ? parent : Path.Combine(parent, "Wordcaps Desktop");
                }
            }
        }

        private async void StartInstall(object sender, EventArgs args)
        {
            if (installed != null)
            {
                Process.Start(new ProcessStartInfo(installed) {
                    UseShellExecute = true, WorkingDirectory = Path.GetDirectoryName(installed)
                });
                Close();
                return;
            }
            string directory = destination.Text.Trim();
            if (directory.Length < 3 || directory[1] != ':' ||
                (directory[2] != '\\' && directory[2] != '/'))
            {
                MessageBox.Show(this, "Choose an absolute path on a local drive.", Text);
                return;
            }
            running = true;
            destination.Enabled = browse.Enabled = install.Enabled = false;
            progress.Visible = true;
            status.Text = "Preparing installation...";
            try
            {
                installed = await Task.Run(() => Install(directory, line =>
                    BeginInvoke((Action)(() => { if (running) status.Text = line; }))));
                status.Text = "Installation complete.";
                install.Text = "Open Wordcaps";
            }
            catch (Exception error)
            {
                status.Text = "Installation could not finish.";
                MessageBox.Show(this, error.Message, Text, MessageBoxButtons.OK, MessageBoxIcon.Error);
                destination.Enabled = browse.Enabled = true;
            }
            finally
            {
                running = false;
                progress.Visible = false;
                install.Enabled = true;
            }
        }
    }
}
