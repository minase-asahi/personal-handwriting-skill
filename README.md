# Personal Handwriting · 个人笔迹

**把自己的笔迹照片放进项目文件夹，再发一段提示词。** 电脑上的 Agent 会识别、切字，下载模型权重和字形模板，优先用显卡生成 6,763 个汉字。你可以把字库留在本机，也可以让 Agent 把工具和字库一起保存到你的 GitHub 私有仓库。

![落霞与孤鹜齐飞，秋水共长天一色。](docs/images/tengwangge.png)

*王勃《滕王阁序》节选。图中 14 个汉字来自样图采集，标点使用通用字形。这张图只演示排版。*

## 第一次使用

1. **打开一个本地项目文件夹。** 在电脑上新建一个文件夹，例如 `字体测试`，用能看图、联网、读写文件和运行 Python 的 Agent 打开它。
2. **放入笔迹照片。** 把一张或多张自己手写汉字的照片直接放在这个文件夹里，例如 `字体测试/笔迹.jpg`。也可以直接把照片发到对话里，选一种方式就行。手头有多少就提供多少，可附上数字、大小写字母、常用英文单词和符号。尽量拍清楚，保持书写风格一致，避开签名、证件和个人信息。**照片请放在公开代码仓库之外。**
3. **复制下面的提示词。** 如果只想把字库留在本机，去掉最后一段 GitHub 授权即可。

```text
请用我的笔迹完整建库。优先使用我在本次对话附上的笔迹照片。没有附件时，只在当前项目文件夹的顶层找我的笔迹照片。找不到照片或无法确定用哪张时，先问我。

请将 https://github.com/minase-asahi/personal-handwriting-skill 的 main 分支下载到单独的子文件夹，按 skills/personal-handwriting/SKILL.md 执行。
自动安装依赖，识别切字并核对。复用已校验的资源，缺少时优先从本项目的 GitHub Releases 下载 SDT 权重和中文模板并校验。
跨页选取最多 300 个不同的合格汉字参与训练，不足就全用。额外样本最多留 24 个验证、40 个测试。数字、大小写字母、整词和符号单独统计。优先用 NVIDIA 显卡生成 6763 个汉字并训练个人笔画与混排模型，试写一段中英混排文字。完成后给我样张、覆盖统计和下次调用口令。

我授权你在当前已登录的 GitHub 个人账号下新建私有仓库 my-handwriting。若同名仓库已存在，先问我新名字，不要覆盖。只上传这个 Skill 和我的成品字库（含无序的训练单字清单及整词拼写），不上传原图、正文、训练报告、模型权重或凭据。核实成功后给我私库链接。
```

### 私库是什么？

这个公开仓库提供通用工具。**私库**是你自己 GitHub 账号下的私有仓库，只有你和获得授权的人或应用能访问。它保存工具和你的成品字库。换电脑后，只要 Agent 能访问这个私库并运行 Python，就能用你的字写新内容，无需重新发照片、下载模型或使用显卡。

`my-handwriting` 是示例仓库名。如果已经有正式字库，想单独测试，可以把提示词里的仓库名换成 `my-handwriting-test`。

**下次使用**时，把下面的仓库名换成你实际使用的名字即可。

> 从我的 GitHub 私库 my-handwriting 读取个人笔迹，用我的字写「山高水长，后会有期。」

### 第一次调用时会发生什么

1. **读取照片。** 本地项目先登记顶层照片。Agent 逐页转写或标框、核对切字，无法使用的照片记录跳过原因。即使前几页已有足够参考字，也要检查其余照片。用户无需写 JSON。每轮从各页选取不同的合格汉字，最多 300 个。只有 1 个时也可以运行，样本太少时相似度可能较低。没有可用汉字时只做本地小字库和试写，跳过中文模型和自动部署。
2. **自动准备模型。** Agent 复用兼容环境，必要时在独立环境安装依赖。首次建库优先从 [GitHub Releases](https://github.com/minase-asahi/personal-handwriting-skill/releases/tag/sdt-zh-v1) 下载约 274 MB 的中文权重和 28 MB 的字形模板，依赖另计。文件通过 SHA-256 校验后缓存。GitHub 下载失败时自动尝试作者的原始下载源。
3. **生成字库。** [SDT](https://github.com/dailenson/SDT) 先生成 GB 2312 的 6,763 个汉字。基础权重保持不变，另一个小模型根据选中的字学习落笔位置和笔画粗细。默认导出模型字形，出图时无需 GPU。需要保留原始字形的用户可以选 `--mode ink`。模型可能写错，请检查样图。

   数字按 0–9、字母按 26 个大写和 26 个小写分别统计，英文整词按原拼写独立采集。它们与标点、数学符号都不占汉字名额。同一标签最多保留 64 种写法，超限时均匀抽取并报告舍弃量。有合格配对样本时，模型为 310 个基础字符迁移风格，未采过的字符不计入训练命中。无配对样本时使用通用字形。只提供整词样本不会覆盖单个字母。
4. **试写和部署。** Agent 给出 PNG 和覆盖情况。保留了提示词中的 GitHub 授权时，Agent 会新建私库，只上传工具和字库，写入后核对远端文件与提交号。同名库不会被覆盖。若 GitHub 需要登录，完成授权后仅继续部署。

需要 Python 3.11 或 3.12。私库写入需要已登录的 GitHub CLI 和创建私库权限。安装、登录或外部写入时，宿主可能要求授权。只支持文字问答的环境无法执行。使用附件时请了解所用 Agent 如何处理数据。私库中的字形可被重复使用，历史提交可能保留这些数据。

### 到底用了多少样本？

默认 `onboard` 使用以下配置。[训练细节](skills/personal-handwriting/references/sdt.md)和本机运行的 `report.json` 可供核对。

| 训练部分 | 选样和训练方式 |
| --- | --- |
| 汉字笔画 | 跨页轮选最多 300 个不同的合格汉字，40 轮，每批 12 个，种子 1300。额外的合格字最多 24 个验证、40 个测试。验证集用于选轮次，测试集只用于最后评估。没有验证字就用第 40 轮。 |
| 数字、符号与字母 | 用能和基础字形配对的样本在 CPU 上训练 8 轮，每批 32 个，种子 143。按字符留出评估、交叉验证后用全部配对样本拟合。只有一个字符时跳过评估。 |
| 英文字母与整词轮廓 | 有合格样本时训练 120 轮，每批 18 个，种子 14781。精确匹配的词使用整词字形，新词按字母和间距规则排版。 |

例如有 180 个合格汉字时就训练 180 个。即使最终可以写 6,763 个汉字，实际训练字数仍是 180。看 `sample_counts` 了解采集覆盖，看 `training.han.train_count` 和 `training.mixed` 了解实际训练量。混排配对与字母轮廓可能用到同一份样本，不能相加。`--mode ink` 保留原始字形优先，用冻结的 SDT 扩字，跳过个人模型训练。

`render` 的 `sample_rate` 按非空白字符位置计算。直接采用原字、命中训练过的单字或完整词形计入，组词时逐字母计算。旧库缺少训练记录时，未知数量见 `unknown_characters`，命中率可能为空。该比例不代表笔迹相似度。

### 下载中断或提示配额用尽怎么办？

保留项目文件夹和缓存，在原对话里发下面这句话即可。已核对的字不需要再切，已验证的文件不需要再下载。也可以按[离线导入说明](skills/personal-handwriting/references/sdt.md)手动准备文件。

> 请把最新版 main 下载到新的代码子文件夹，保留原有文件和本地修改。复用上次的切字结果和模型缓存，从下载中断处继续建库。沿用我之前的上传授权范围。

## 遇到缺字怎么办

默认用 `check` 检查无法显示的字符。`check --grid NEW_GRID` 或直接出图遇到缺字时，按首次出现顺序生成 A4 补写表（PNG 和 PDF）。写完拍照发回，核对后补入新版本，再用原文复查。缺字时整篇暂停，不改原文、不跳字，也不会拿印刷体填空。

- **只缺几个字**，可以直接在白纸上按顺序各写一次，字间多留一点空白。使用打印表时写在空框里，拍照保留四角黑块。
- **缺很多常用汉字**，有足够样本时可让代理自动准备模型并扩充。模型字表外的字仍需亲笔补写。例如《滕王阁序》里的「棨、襜、騑」。征得同意后，只把指定缺字作为亲笔字形补入模型版。重新训练不会扩大 GB 2312 字表。
- **某个字写错了**，让代理纠正采集标注，用全部核对过的照片重新建库。亲笔优先模式可以只替换指定字的原始写法。

以仓库根目录为起点，假设已经有字库 `OLD` 和已核对的采集目录 `CAP`，请用实际路径替换。只补入已确认无法显示的字符，旧库保持原样。

```sh
python -B skills/personal-handwriting/scripts/handwriting.py build --extend OLD --ink CAP/ink.json --supplement 棨襜騑 --out NEW
python -B skills/personal-handwriting/scripts/handwriting.py check --profile NEW --input draft.txt
```

另加 `--personal` 检查既无亲笔字形又无单字训练记录的字符。旧库记录不全时另列 `unknown_training`。只看保留的原始字形用 `--direct-only`。这些检查可能列出能正常显示的字符。

## 可以怎样说

| 需要 | 发给代理的话 |
| --- | --- |
| 出图 | 用 `$personal-handwriting` 把附件排成 A4 黑色手写 PNG，保留段落、数字和上下标。 |
| 补字 | 检查这段话，分别列出无法显示的字符和还没有亲笔写法的字，生成补写表。 |
| 透明图层 | 用我的字写“山川湖海”，输出透明背景的 PNG。 |
| 记住字库 | 在这台设备上把刚才试写通过的版本设为默认。 |
| 跨设备使用 | 先预演把这份亲笔小字库部署到我的新 GitHub 私有仓库，给我看覆盖范围、目标和文件清单，等我确认再提交。 |

默认模型版使用训练导出的字形，亲笔优先版会先查原始字形。未见字和通用符号可能与本人笔迹有差异。透明图层需另行合成到背景照片。

支持 TXT、Markdown、DOCX 和文本型 PDF。Markdown 公式和代码块保留文本及运算符，不做 LaTeX 二维排版。Word 导入可读取正文内容控件、表格、不换行连字符和常用上下标，例如 `M12‑1.5`、`25 mm²` 和 `H₂O`。遇到正文插图、嵌入对象或无法转换的公式，脚本会提示先转写。页眉页脚、脚注、自动编号和扫描页请另行核对。缺字检查只检查成功提取的文字。

## 本地运行

以下面向希望检查具体步骤的开发者。普通使用直接复制上面的提示词。首次建库从仓库根目录启动，路径替换为仓库外的私有工作目录。Agent 负责[标注和核对](skills/personal-handwriting/references/workflow.md)，首次建库优先用项目模式。假设照片在 `../work` 顶层，代码仓库与该目录分开。

```sh
python -B skills/personal-handwriting/scripts/bootstrap.py workspace --root ../work
# Agent 将第一页标注写入清单中的 spec 路径
python -B skills/personal-handwriting/scripts/bootstrap.py workspace --root ../work --capture 1
# 对照原图检查 review.png，核对通过后执行
python -B skills/personal-handwriting/scripts/bootstrap.py workspace --root ../work --approve 1
# 逐页处理完毕后执行
python -B skills/personal-handwriting/scripts/bootstrap.py onboard --project ../work
```

项目文件集中在 `../work/local/handwriting/`。项目模式每次建库使用独立的 `runs/编号/`，包含字库 `profile`、样张 `proof` 和逐页统计 `report.json`。已核对的旧采集目录仍可使用 `onboard --capture CAP1 --capture CAP2 --out NEW`，该方式只检查传入的目录，也在 NEW 保存报告。只有已授权新建时才给 `onboard` 加上 `--create-private OWNER/my-handwriting`。已生成的字库可以单独 [部署](skills/personal-handwriting/references/workflow.md)，无需重新推理。

## 隐私与部署

- 只使用本人或已获明确授权的笔迹。若使用云端代理，上传图片之前先了解该服务如何处理附件。
- 原照片、正文、字库和模型请保存在公开仓库之外。不要把你的字库提交到本项目、公开分支或 Issue。
- [忽略规则](.gitignore) 覆盖常见的原图、文档、字库、模型和本地工作目录。已被 Git 跟踪的文件仍会提交。推送前用 `git diff --cached --name-only` 核对待提交的文件。
- 私库部署需要已登录的 GitHub CLI。完整字库可直接预演，已核对的亲笔小字库可用 `--allow-partial` 预演。小字库不会覆盖远端完整库。脚本仅在明确确认后写入本人名下的私有仓库。部署内容包括运行代码、可复用字形、实际训练的无序单字符集合和可读的整词拼写。排除敏感单词。即使删除文件，历史提交也可能保留字形。
- 手机或其他设备需要能访问该私库并运行 Python 的环境。使用已有字库时无需再次运行模型。

## 运行测试

安装 [基础依赖](skills/personal-handwriting/requirements.txt) 后，在仓库根目录运行 `python -B -m unittest discover -s tests -v`。测试使用临时生成的几何笔画和文档，覆盖采集、建库、缺字检查、文档导入、分页、打包与离线部署预演。测试不需要个人笔迹、模型权重或 GitHub 凭据。基础环境会跳过可选训练测试，完整测试还需要[训练依赖](skills/personal-handwriting/references/sdt.md)。

## 复用与许可

本项目的原创代码使用 [MIT 许可证](LICENSE)。独立分发的 Skill 也包含许可证。第三方代码保留各自的许可声明，用户提供的笔迹和本地字库不随项目分发。

- 照片处理和补写表复用 [Elizhng/personal-handwriting](https://github.com/Elizhng/personal-handwriting/tree/82317b1908d8f8805d5bbcc7141effc5ae777c90) 的部分代码，附 [MIT 许可](skills/personal-handwriting/references/Elizhng-MIT.txt)。
- 扩字采用 [dailenson/SDT](https://github.com/dailenson/SDT/tree/ba1da572c5c9947a192672e7de639987b878603f) 的推理模块，附 [SDT 和 PyTorch 许可声明](skills/personal-handwriting/scripts/sdt_core/LICENSE)。[中文权重与字形模板](https://github.com/minase-asahi/personal-handwriting-skill/releases/tag/sdt-zh-v1)单独提供，保留上游来源和使用条件。本项目不分发训练样本。
