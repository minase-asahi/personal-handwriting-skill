# 用 SDT 扩充汉字

适用于用户只写了一部分汉字，希望用同一批参考字生成更多汉字的情况。脚本使用预训练权重做推理，不训练个人模型。只处理 GB 2312 的 6763 个汉字。英文、数字、符号与亲笔字走 Skill 的采集和排版流程。已持有成品字库时，直接用字库出图即可。

## 准备一次

先看 `check` 返回的 `sdt_candidates`。仅对这些缺字考虑模型试写。若只有 `handwrite_required`，直接采集缺字，跳过模型安装。模型环境与日常排版环境可分开。

只使用用户有权使用的本地资源。运行脚本不会下载模型、安装软件或上传任何内容。缺少依赖或数据时，先核对用户已有文件和授权，列出缺少项。用户可以先按已有亲笔字出图。

- 使用 Python 3.10 以上、Pillow、NumPy、PyTorch 2.6 以上、与 PyTorch 匹配的 torchvision 和 einops。按 [PyTorch 官方环境选择器](https://pytorch.org/get-started/locally/) 选择 CPU 或适合本机的 CUDA 构建，使用独立环境。已在 Python 3.12、torch 2.10、torchvision 0.25 和 einops 0.8 上做过小样推理。
- [SDT 源项目](https://github.com/dailenson/SDT/tree/ba1da572c5c9947a192672e7de639987b878603f)的推理代码随本 Skill 发布，保留 [MIT 许可](../scripts/sdt_core/LICENSE)。本版本仅保留推理所需模块，改用包内导入、离线 ResNet 初始化、元组索引和跟随输入设备的张量。
- 预训练权重和字形模板另行获取并遵守其各自的授权。不要将它们放进要部署的目录。可以复用已准备好的本地模型目录。新环境从[作者的权重目录](https://drive.google.com/drive/folders/164kJ6VbRUBoOgLDnRVj1iyTLju35LErk)取得中文 checkpoint，从[作者的数据目录](https://drive.google.com/drive/folders/17Ju2chVwlNvoX7HCKrhJOqySK-Y-hU8K)仅提取 Chinese_content.pkl。无需其他人的手写训练集。
- `--runtime` 指向包含 `model` 子目录的根目录。脚本只读取下表中的数据，不导入该目录中的代码。校验失败时停止，勿绕过校验。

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

## 先试写，再扩充

从同一书写者同一风格中选取 15 至 64 张清晰的单字 PNG，黑字白底或透明底，一张一个汉字，放到独立文件夹。排除表格线、印刷字、涂改、相邻笔画和页眉。优先选择结构各异的字。已有 64 × 64 灰度字样可直接使用。若试写连成一片，优先检查样本是否过粗、粘连或包含多字。

从 Skill 根目录运行，替换示例路径。用户确认风格时，尽量选没有出现在参考样本中的字。小样不能作为完整字库发布。

```sh
python -B scripts/handwriting.py expand --runtime local-runtime --samples local-refs --preview 松竹梅兰 --out local-proof/preview.json.gz
```

预览一次限 1 至 96 个不同汉字。将小样交给同一 Skill 的字库导入和出图步骤，核对可读性、风格与缺笔情况。确认后再生成完整字库。

```sh
python -B scripts/handwriting.py expand --runtime local-runtime --samples local-refs --out local-bank/sdt.json.gz --batch 8 --device auto
```

- 默认优先 CUDA，无可用 CUDA 时使用 CPU。CPU 全量推理可能耗时较长，先用单字估算。`--batch` 取值 1 至 32，显存不足时调小。不同设备和批次的结果可能略有差异。
- 进度写到标准错误流。输出为 `sdt-pen-v1` 压缩 JSON，仅含轨迹、格式、笔宽。不会覆盖已有文件。遇到截断会减小批次并增加解码长度重试，持续失败则停止，不导出残缺的全量包。
- 全量成功应报告 `characters=6763`、`preview=false` 和文件 SHA-256。轨迹合法不等于字形正确，请抽样检查并优先使用已核对的亲笔字。生成的个人笔迹同样需要防止未经授权的公开或外传。
