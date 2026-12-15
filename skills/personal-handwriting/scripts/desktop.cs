using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;

internal static class LocalWriter
{
    internal static readonly string Root = AppDomain.CurrentDomain.BaseDirectory;
    internal static readonly string Output = Path.Combine(Root, "手写输出");
    internal static readonly Encoding Utf8 = new UTF8Encoding(false, true);
    const string PythonDigest = "@@PYTHON_DIGEST@@";

    internal sealed class RenderResult
    {
        internal readonly string DirectoryPath;
        internal readonly string Notice;

        internal RenderResult(string directoryPath, string notice)
        {
            DirectoryPath = directoryPath;
            Notice = notice;
        }
    }

    internal static RenderResult Run(char kind, string value)
    {
        // Document paths and all user text travel only through the input stream.
        var payload = Utf8.GetBytes((kind == 'S' ? kind : Char.ToLowerInvariant(kind)) + value);
        if (payload.Length > 65536) throw new InvalidDataException("内容太长，请分段生成。");
        string path = Path.Combine(Root, ".runtime", "python.txt");
        if (new FileInfo(path).Length > 65536) throw new InvalidDataException("请检查 Python 路径。");
        byte[] config = File.ReadAllBytes(path);
        using (var sha = SHA256.Create()) {
            var digest = BitConverter.ToString(sha.ComputeHash(config)).Replace("-", "");
            if (!digest.Equals(PythonDigest, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("运行环境记录已变，请让 Agent 重新生成入口。");
        }
        string python = Utf8.GetString(config);
        if (!Path.IsPathRooted(python) || !File.Exists(python))
            throw new InvalidDataException("找不到建库时的 Python，请让 Agent 修复本地环境。");
        var job = new ProcessStartInfo(python, @"-I -B -X utf8 .runtime\scripts\desktop.py") {
            WorkingDirectory = Root, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Utf8, StandardErrorEncoding = Utf8
        };
        using (var process = Process.Start(job)) {
            var errors = process.StandardError.ReadToEndAsync();
            using (var input = process.StandardInput.BaseStream)
                input.Write(payload, 0, payload.Length);
            string reply = process.StandardOutput.ReadToEnd();
            process.WaitForExit();
            errors.Wait();
            if (reply.StartsWith("ERROR\t")) throw new InvalidDataException(reply.Substring(6));
            var fields = reply.Split('\t');
            if (process.ExitCode != 0 || fields.Length != (kind == 'S' ? 3 : 4) || fields[0] != "OK")
                throw new InvalidDataException("请让 Agent 检查 .runtime 和 Python 依赖。");
            if (kind == 'S') return new RenderResult("", "");
            string dir = Path.Combine(Output, fields[2]);
            if (Path.GetFileName(fields[2]) != fields[2] || !Directory.Exists(dir))
                throw new InvalidDataException("请检查手写输出文件夹。");
            return new RenderResult(dir, fields[3]);
        }
    }
}

internal sealed class MainForm : Form
{
    readonly TextBox input = new TextBox();
    readonly Label status = new Label();
    readonly Button choose = new Button();
    readonly Button view = new Button();
    readonly Button write = new Button();
    string output = LocalWriter.Output;
    bool busy;

    internal MainForm()
    {
        Font = new Font("Microsoft YaHei UI", 10);
        Text = "手写";
        StartPosition = FormStartPosition.CenterScreen;
        ClientSize = new Size(580, 348);
        MinimumSize = new Size(470, 310);
        input.Multiline = true;
        input.AcceptsReturn = true;
        input.ScrollBars = ScrollBars.Vertical;
        input.MaxLength = 65000;
        input.SetBounds(14, 14, 552, 236);
        input.Anchor = AnchorStyles.Left | AnchorStyles.Top | AnchorStyles.Right | AnchorStyles.Bottom;
        input.TextChanged += delegate { RefreshActions(); };
        status.Anchor = AnchorStyles.Left | AnchorStyles.Right | AnchorStyles.Bottom;
        status.SetBounds(14, 255, 552, 36);
        status.TextAlign = ContentAlignment.MiddleLeft;
        status.UseMnemonic = false;
        status.AutoEllipsis = true;
        status.Text = "输入文字，或拖入 TXT、MD、DOCX、文字版 PDF。";
        Controls.AddRange(new Control[] { input, status });
        Setup(choose, "选择文档…", 14, AnchorStyles.Left, Pick);
        Setup(view, "打开输出", 134, AnchorStyles.Left, Reveal);
        Setup(write, "生成图片", 454, AnchorStyles.Right, delegate { Start('T', input.Text); });
        foreach (Control control in new Control[] { this, input, status, write, view, choose }) {
            control.AllowDrop = true;
            control.DragEnter += (s,e) => e.Effect = !busy && e.Data.GetDataPresent(DataFormats.FileDrop)
                ? DragDropEffects.Copy : DragDropEffects.None;
            control.DragDrop += (s,e) => AcceptFiles(e.Data.GetData(DataFormats.FileDrop) as string[]);
        }
        FormClosing += (s,e) => {
            if (busy && e.CloseReason == CloseReason.UserClosing) {
                status.Text = "正在生成图片，请稍候再关闭。"; e.Cancel = true;
            }
        };
        KeyPreview = true;
        KeyDown += (s,e) => {
            if (e.Control && e.KeyCode == Keys.Enter) { e.SuppressKeyPress = true; write.PerformClick(); }
        };
        RefreshActions();
    }

    void Setup(Button button, string text, int left, AnchorStyles edge, EventHandler click)
    {
        button.Text = text;
        button.Anchor = AnchorStyles.Bottom | edge;
        button.SetBounds(left, 295, 112, 38);
        button.Click += click;
        Controls.Add(button);
    }

    void RefreshActions()
    {
        choose.Enabled = !busy;
        input.ReadOnly = busy;
        write.Enabled = !busy && !String.IsNullOrWhiteSpace(input.Text);
        view.Enabled = !busy && Directory.Exists(output);
    }

    void Pick(object sender, EventArgs e)
    {
        using (var dlg = new OpenFileDialog {
            Filter = "文档|*.txt;*.md;*.docx;*.pdf", RestoreDirectory = true
        }) {
            if (dlg.ShowDialog(this) == DialogResult.OK) Start('F', dlg.FileName);
        }
    }

    void Reveal(object sender, EventArgs e)
    {
        try {
            if (!Directory.Exists(output)) throw new DirectoryNotFoundException();
            Process.Start(new ProcessStartInfo(output) { UseShellExecute = true });
        } catch (Exception) { status.Text = "请在项目下的「手写输出」文件夹查看。"; }
    }

    internal void AcceptFiles(string[] files)
    {
        if (files != null && files.Length == 1) Start('F', files[0]);
        else status.Text = "请一次拖入一份文档。";
    }

    async void Start(char kind, string value)
    {
        if (busy) return;
        busy = true;
        RefreshActions();
        status.Text = "正在排版…";
        try {
            var result = await Task.Run(() => LocalWriter.Run(kind, value));
            output = result.DirectoryPath;
            var count = Directory.GetFiles(output, "page-*.png").Length;
            status.Text = "已生成 " + count + " 张。" + (result.Notice.Length == 0
                ? "保存在 手写输出\\" + Path.GetFileName(output) : result.Notice);
        } catch (InvalidDataException error) { status.Text = error.Message; }
        catch (Exception) { status.Text = "未能生成图片，请检查个人字库和本地运行环境。"; }
        finally { busy = false; RefreshActions(); }
    }
}

internal static class App
{
    [STAThread]
    static int Main(string[] args)
    {
        if (args.Length > 0 && args[0].StartsWith("--", StringComparison.Ordinal)) {
            try {
                if (args.Length == 1 && args[0] == "--self-test") LocalWriter.Run('S', "");
                else if (args.Length == 2 && args[0] == "--render-document")
                    LocalWriter.Run('F', Path.GetFullPath(args[1]));
                else if (args.Length == 1 && args[0] == "--render-stdin") {
                    using (var reader = new StreamReader(Console.OpenStandardInput(), LocalWriter.Utf8)) {
                        var buffer = new char[65537];
                        int size = reader.ReadBlock(buffer, 0, buffer.Length);
                        LocalWriter.Run('T', new string(buffer, 0, size));
                    }
                } else return 2;
                return 0;
            } catch (Exception ex) {
                Console.Error.WriteLine(ex.Message);
                return 2;
            }
        }
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        var window = new MainForm();
        if (args.Length != 0) window.Shown += delegate { window.AcceptFiles(args); };
        Application.Run(window);
        return 0;
    }
}
