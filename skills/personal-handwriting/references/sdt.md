# 用 SDT 扩充汉字

完整建库使用 `onboard`。先冻结 SDT 模型，分批编码所选汉字并扩至 6763 字。再以这些汉字的真实笔迹为目标，训练一个校正笔画位置与粗细的小模型。数字、大小写字母、符号与英文整词分别计数，用另一组小模型学习。未采集的字符只能估计风格。可用配对样本会为 310 个基础字符迁移风格，完全没有配对时使用通用混排字符。单独运行 `expand` 只执行 SDT 推理。

默认导出笔画、可变笔宽、混排字形及可用的英文整词。无须分发照片、训练权重或原始采集文件。保留旧式亲笔优先流程可用 `onboard --mode ink`，它跳过适配训练并保留通过核对的字形。成品库可以在 CPU 上离线出图。

## 默认训练配置

- **选字**。从已核对页面轮流选合格的不同汉字，前 300 个以内全部用于 SDT 参考和个人笔画训练。额外的不同字最多取 64 个，排除与已选字像素重复的样本。按 24∶40 分给验证集和测试集，只有一个时放到测试集。各集合按固定哈希排序，互不重叠。若训练集中两个标签的标准化灰度图完全相同，先核对标签再继续。已有 128 × 128 标准样本整幅缩至 64 × 64，再细化。
- **汉字**。6,711 个可训练参数，40 轮，每批 12 个，种子 1300。AdamW 初始学习率 0.004，权重衰减 0.01，余弦退火至 0.00018，梯度范数上限 0.5。按验证集三种尺度的 Dice 均分选最佳轮。无验证集就用最后一轮并标明原因。有测试字时只在选定之后评价一次，与冻结 SDT 对照。没有留出样本时不报告泛化分数。
- **数字、符号和字母配对**。有可用配对时在 CPU 上用 AdamW 训练 8 轮，每批 32 个，种子 143。至少两个不同字符时，按字符随机留出约五分之一作评估，再做最多五折交叉验证，最后用全部配对样本重新拟合。验证名单由输入和种子决定。没有配对样本时跳过。
- **英文轮廓**。有可用字母或整词样本时，用 OpenCV 处理轮廓，AdamW 训练 120 轮，每批 18 个，种子 14781，CPU 导出。只有精确匹配的词使用整词轮廓。新词按字母组合，间距由排版规则决定。单字母可以同时参与两种训练，整词不折算成单字母。
- **复查**。读取本次 report.json 中的 training.han、training.mixed、training.missing_letters 和 training.missing_digits。统计采集、实际训练、生成覆盖和出图来源时分别给出单位。数字与字母缺样不阻断扩字。种子相同也可能因 GPU 并行计算和取整产生细微差异。已有验收库应保留至新版本通过验收。

## 完整建库的默认入口

使用 Python 3.11 或 3.12。先让 Agent 读取照片并按 [操作手册](workflow.md) 运行 workspace，核对所有照片，再执行下面的命令。命令参数用实际绝对路径。无需用户自行找模型、整理 PNG 或写脚本。

```sh
python -B scripts/bootstrap.py onboard --project PROJECT
```

- 项目模式按页轮流检查候选单字，跳过重复和不可用样本，最多选 300 个不同的可用汉字。只有 1 至 14 个时会提示样本偏少，仍继续执行。没有可用汉字时只生成本地局部字库和预览。并非每页都能入选。运行目录 NEW 位于 `PROJECT/.runtime/runs/编号`，核对统计在 NEW/report.json。日常使用 `PROJECT/个人字库/`，旧工程保留原运行目录。
- 续做手动采集可改用 `onboard --capture CAP1 --capture CAP2 --out NEW`，每个 CAP 对应一份已核对的采集目录，可只给一份。同样按页轮流选择，合格数量不足 300 时使用全部合格的不同汉字。原始采集留在本地。优先安排清晰、多样的参考样本。结果位于 NEW/profile 和 NEW/proof。需要新建本人私库且已有明确授权时追加 `--create-private OWNER/REPO`。
- 入口优先复用匹配的解释器，否则使用用户目录下的独立虚拟环境。依赖为 requirements.txt、einops 0.8.1、opencv-python-headless 4.13.0.92、torch 2.13.0 与 torchvision 0.28.0。自动模式优先复用已通过 CUDA 实测的匹配环境。需要选择 [PyTorch 官方安装源](https://pytorch.org/get-started/previous-versions/) 时，Linux 和 Windows 从 `nvidia-smi` 的 `CUDA Version` 或 `CUDA UMD Version` 读取驱动支持的版本上限。13.0 及以上选 cu130，12.6 至低于 13.0 选 cu126，安装后实测 CUDA。版本更低或无法识别时默认使用 CPU，macOS 采用 PyPI 构建。可指定 `--device cuda` 要求使用显卡，或 `--device cpu`。显存紧张时自动减小推理批次。
- 项目模式缓存位于新项目的 `PROJECT/.runtime/model` 或旧项目的 `PROJECT/local/handwriting/runtime/model`，手动模式默认缓存位于 `~/.personal-handwriting/runtime/model`。先校验已有文件。缺少的文件优先从 [GitHub Releases · sdt-zh-v1](https://github.com/minase-asahi/personal-handwriting-skill/releases/tag/sdt-zh-v1) 获取。[中文权重](https://github.com/minase-asahi/personal-handwriting-skill/releases/download/sdt-zh-v1/checkpoint-iter199999.pth)为 273,587,031 字节，[参考模板](https://github.com/minase-asahi/personal-handwriting-skill/releases/download/sdt-zh-v1/Chinese_content.pkl)为 27,982,462 字节。依赖另计。两份文件都用脚本内置的 SHA-256 核验。下载公开附件无需 GitHub 登录。
- 单个附件不可用时，仅对该文件尝试原始来源。权重来自作者的[中文权重目录](https://drive.google.com/drive/folders/164kJ6VbRUBoOgLDnRVj1iyTLju35LErk)。模板来自作者的[数据目录](https://drive.google.com/drive/folders/17Ju2chVwlNvoX7HCKrhJOqySK-Y-hU8K)，程序通过 HTTP Range 读取 ZIP 索引和模板，不拉取完整训练集。`fetch` 和 `onboard` 的资源报告中，`sources` 按文件列出 `cache`、`github` 或 `upstream`。
- 若下载中断或原始来源限流，保留已核对的采集目录、运行目录和权重的 `.part` 文件。用最新脚本和相同的 `--project` 路径重试，手动模式沿用原 `--runtime`，服务器支持时续传。已完成建库而仅部署失败时，直接重试部署。如果需要离线导入，可从上述 Release 或作者的[百度网盘](https://pan.baidu.com/s/1RNQSRhBAEFPe2kFXsHZfLA?pwd=xu9u)（提取码 xu9u）取得同版文件。使用下方 `prepare` 导入，不要跳过校验或把这些资源提交到个人字库。
- 可用 `python -B scripts/handwriting.py fetch` 单独准备或检查资源，无须先安装深度学习依赖。即使在项目根目录，`fetch` 默认也使用用户缓存。要预备新项目的缓存，先用 `workspace` 初始化，再执行 `python -B scripts/handwriting.py fetch --runtime PROJECT/.runtime`。旧项目改用 `PROJECT/local/handwriting/runtime`。`--runtime` 指向包含 `model/` 的目录。`onboard --project PROJECT` 自动选用项目缓存，禁止另传 `--runtime`、`--capture` 或 `--out`。手动模式下 `fetch` 和 `onboard` 可指定相同的 `--runtime ROOT`。
- [SDT 源项目](https://github.com/dailenson/SDT/tree/ba1da572c5c9947a192672e7de639987b878603f)的推理代码随本项目发布，保留 [许可](../scripts/sdt_core/LICENSE)。本版使用包内导入、离线 ResNet 初始化、共享风格编码和增量解码。程序不从缓存目录导入代码。

## 已有文件及离线导入

| 相对路径 | SHA-256 |
| --- | --- |
| `model/checkpoint-iter199999.pth` | `e23ae03af8099c9fa09bc4f1b80dad3f3457cc73e651e4f6e23ff6aa1e41aa89` |
| `model/Chinese_content.pkl` | `374779cb759382e3c440c7d689ad280799c72b5d3ca9c63a7cb9b8efaa865047` |
| 已有转换版 `model/templates.npz`，可替代上一行 | `732ea25af939d424ef147a7597c59ade8001158ee13c6a145fe4fdd2241c5fdc` |

已有两个源文件时，可让脚本核对后自动复制到本地运行目录。已经就位则只检查。复制前会校验两份文件，遇到不同内容的目标会停止。

```sh
python -B scripts/handwriting.py prepare --runtime local-runtime --checkpoint SOURCE/checkpoint-iter199999.pth --template SOURCE/Chinese_content.pkl
python -B scripts/handwriting.py doctor --runtime local-runtime --samples local-refs
```

检查 `issues` 中的全部缺项、样本数量及两项 `verified`。文件数不代表样本质量。权重校验后以 `weights_only=True` 加载并严格核对参数。模板优先读取禁用 pickle 的 NPZ。若仅有指定的 PKL，脚本只提取字符和像素的字面量，不执行反序列化。

## 分步调试和可选小样

从同一书写者同一风格中选取 1 至 300 张不同汉字的清晰单字 PNG，黑字白底或透明底，一张一个汉字，放到独立文件夹。文件名需包含对应汉字或其十六进制码位，如 `山.png`、`5C71.png` 或采集目录中的 `001-5C71.png`。排除表格线、印刷字、涂改、相邻笔画和页眉。优先选择结构各异的字。已有 64 × 64 灰度字样可直接使用。若试写连成一片，优先检查样本是否过粗、粘连或包含多字。

从 Skill 根目录运行，替换示例路径。单独试写时，尽量选没有出现在参考样本中的字。小样不能作为完整字库发布。

```sh
python -B scripts/handwriting.py expand --runtime local-runtime --samples local-refs --preview 松竹梅兰 --out local-proof/preview.json.gz
```

预览一次限 1 至 96 个不同汉字。将小样交给同一 Skill 的字库导入和出图步骤，核对可读性、风格与缺笔情况。分步使用时可继续生成完整字库。

```sh
python -B scripts/handwriting.py expand --runtime local-runtime --samples local-refs --out local-bank/sdt.json.gz --batch 8 --device auto
```

- 默认优先 CUDA，无可用 CUDA 时使用 CPU。CPU 全量推理可能耗时较长，先用单字估算。`--batch` 取值 1 至 32，显存不足时调小。不同设备和批次的结果可能略有差异。
- 进度写到标准错误流。输出为 `sdt-pen-v1` 压缩 JSON，仅含轨迹、格式、笔宽。不会覆盖已有文件。遇到截断会减小批次并增加解码长度重试，持续失败则停止，不导出残缺的全量包。
- 全量成功应报告 `characters=6763`、`preview=false` 和文件 SHA-256。轨迹合法不等于字形正确，请抽样检查。默认模型库不得自动叠加原始采集字形。生成的个人笔迹同样需要防止未经授权的公开或外传。
