using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class Program
{
    [STAThread]
    private static void Main()
    {
        string directory = AppDomain.CurrentDomain.BaseDirectory;
        string python = Path.Combine(directory, "venv", "Scripts", "pythonw.exe");
        string script = Path.Combine(directory, "wordcaps_qt.py");

        if (!File.Exists(python) || !File.Exists(script))
        {
            MessageBox.Show(
                "Wordcaps could not find its Python environment or editor files. "
                + "Run Setup.ps1 from this folder, then try again.",
                "Wordcaps", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            return;
        }

        try
        {
            ProcessStartInfo start = new ProcessStartInfo(python, "\"" + script + "\"");
            start.WorkingDirectory = directory;
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            Process.Start(start);
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, "Wordcaps", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }
}
