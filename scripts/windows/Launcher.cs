using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Windows.Forms;

internal static class Launcher
{
    [STAThread]
    private static int Main(string[] options)
    {
        string directory = AppDomain.CurrentDomain.BaseDirectory;
        string python = Path.Combine(directory, "runtime", "python.exe");
        var arguments = new StringBuilder("-B -m artelvyn");
        foreach (string option in options)
            arguments.Append(' ').Append(QuoteArgument(option));
        arguments.Append(" desktop");

        var recentErrors = new Queue<string>();
        try
        {
            var start = new ProcessStartInfo(python, arguments.ToString())
            {
                WorkingDirectory = directory,
                UseShellExecute = false,
                CreateNoWindow = true,
                RedirectStandardOutput = true,
                RedirectStandardError = true
            };
            using (var process = new Process { StartInfo = start })
            {
                process.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs eventArgs)
                {
                    if (eventArgs.Data == null)
                        return;
                    if (recentErrors.Count == 12)
                        recentErrors.Dequeue();
                    string line = eventArgs.Data;
                    recentErrors.Enqueue(line.Length <= 500 ? line : line.Substring(0, 500));
                };
                process.Start();
                process.BeginOutputReadLine();
                process.BeginErrorReadLine();
                process.WaitForExit();
                if (process.ExitCode != 0)
                {
                    string detail = String.Join(Environment.NewLine, recentErrors.ToArray()).Trim();
                    ShowError(detail.Length > 0 ? detail : "The desktop process exited with code " + process.ExitCode + ".");
                }
                return process.ExitCode;
            }
        }
        catch (System.ComponentModel.Win32Exception error)
        {
            ShowError("The packaged Python runtime could not start. " + error.Message);
            return 1;
        }
    }

    private static void ShowError(string message)
    {
        MessageBox.Show(message, "Artelvyn", MessageBoxButtons.OK, MessageBoxIcon.Error);
    }

    private static string QuoteArgument(string value)
    {
        var quoted = new StringBuilder("\"");
        int backslashes = 0;
        foreach (char character in value)
        {
            if (character == '\\')
            {
                backslashes++;
                continue;
            }
            quoted.Append('\\', character == '"' ? backslashes * 2 + 1 : backslashes);
            quoted.Append(character);
            backslashes = 0;
        }
        return quoted.Append('\\', backslashes * 2).Append('"').ToString();
    }
}
