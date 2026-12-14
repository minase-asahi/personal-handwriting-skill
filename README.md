# Personal Handwriting · 个人笔迹

**发一段提示词，附上自己的笔迹照片。** 让电脑上的 Agent 识别、切字，下载模型权重和字形模板，优先用显卡生成 6,763 个汉字，最后把可复用的字库和工具一起存进你新建的 GitHub 私有仓库。

![落霞与孤鹜齐飞，秋水共长天一色。](docs/images/tengwangge.png)

*王勃《滕王阁序》节选。图中 14 个汉字来自样图采集，标点使用通用字形。这张图只演示排版。*

## 第一次使用

在能看图、联网、读写文件和运行 Python 的电脑 Agent 里，附上一张或多张同一人、同一风格的笔迹照片，粘贴下面这段话。尽量拍清楚 20 至 40 个不同的汉字，避开签名、证件和个人信息。

```text
请读取 https://github.com/minase-asahi/personal-handwriting-skill 的 main 分支，按 skills/personal-handwriting/SKILL.md 用我附上的本人笔迹照片完整建库。自动安装所需依赖、下载并校验 SDT 权重和中文模板，识别切字并自行核对，优先用 NVIDIA 显卡扩齐 6763 个汉字，合并亲笔字并试写。我授权你在当前已登录的 GitHub 个人账号下新建私有仓库 my-handwriting，上传这个 Skill 和我的成品字库，不上传原图、正文、模型或凭据，不覆盖同名库。完成后给我样张、覆盖统计、私库链接和下次调用口令。
```

**下次只要说**「从我的 GitHub 私库 my-handwriting 读取个人笔迹，用我的字写『山高水长，后会有期。』」即可。新设备需要能访问该私库并运行 Python。日常出图无需模型和显卡。

### 第一次调用时会发生什么

1. **读取照片。** Agent 自己转写或标框，程序切出单字，Agent 对照核对图排除错误。用户无需写 JSON。至少需要 15 个可用的不同汉字，数量不足时只补差额。
2. **自动准备模型。** 复用兼容环境，否则在独立环境安装依赖。首次下载约 274 MB 的中文权重，并从作者的压缩包中按需提取约 28 MB 的模板。依赖另计。资源经 SHA-256 校验后缓存，下载中断后权重可续传。上游限额、网络受限时保留进度，见 [资源与恢复](skills/personal-handwriting/references/sdt.md)。
3. **生成字库。** [SDT](https://github.com/dailenson/SDT) 用 15 至 64 个单字作风格参考，推理生成 GB 2312 的 6,763 个汉字。优先使用兼容的 CUDA 显卡，没有时可用 CPU，耗时会增加。亲笔版优先，另有 310 个通用混排字符。结果是本工具可读的笔画字库，不需要对每个人微调模型。生成字形可能有误，字表之外仍需补写。
4. **试写和部署。** Agent 给出 PNG 和覆盖情况。上面的提示词已明确授权新建私库。只上传工具和字库，写入后核对远端文件与提交号。同名库不会被覆盖。若 GitHub 需要登录，完成授权后仅继续部署。只想在设备上使用时，删掉提示词中的建仓和上传要求即可。

需要 Python 3.11 或 3.12。私库写入需要已登录的 GitHub CLI 和创建私库权限。安装、登录或外部写入时，宿主可能要求授权。只支持文字问答的环境无法执行。使用附件时请了解所用 Agent 如何处理数据。私库中的字形可被重复使用，历史提交可能保留这些数据。

## 遇到缺字怎么办

程序按首次出现的顺序列出缺字，自动生成 A4 补写表（PNG 和 PDF）。写完拍照发回，核对后补入新版本，再用原文复查。缺字时整篇暂停，不改原文、不跳字，也不会拿印刷体填空。

- **只缺几个字**，可以直接在白纸上按顺序各写一次，字间多留一点空白。使用打印表时写在空框里，拍照保留四角黑块。
- **缺很多常用汉字**，有足够样本时可让代理自动准备模型并扩充。模型字表外的字仍需亲笔补写。例如《滕王阁序》里的「棨、襜、騑」。
- **某个字写错了**，告诉代理“把‘秋’的旧写法全部替换成这次的”。普通补样会同时保留新旧写法。

## 可以怎样说

| 需要 | 发给代理的话 |
| --- | --- |
| 出图 | 用 `$personal-handwriting` 把附件排成 A4 黑色手写 PNG，保留段落、数字和上下标。 |
| 补字 | 检查这段话，分别列出无法显示的字符和还没有亲笔写法的字，生成补写表。 |
| 透明图层 | 用我的字写“山川湖海”，输出透明背景的 PNG。 |
| 记住字库 | 在这台设备上把刚才试写通过的版本设为默认。 |
| 跨设备使用 | 先预演把这份亲笔小字库部署到我的新 GitHub 私有仓库，给我看覆盖范围、目标和文件清单，等我确认再提交。 |

出图优先使用核对过的亲笔字形。模型扩充的汉字和通用符号可能与本人笔迹有差异。透明图层需另行合成到背景照片。

支持 TXT、Markdown、DOCX 和文本型 PDF。Word 导入可读取正文内容控件、表格、不换行连字符和常用上下标，例如 `M12‑1.5`、`25 mm²` 和 `H₂O`。遇到正文插图、嵌入对象或无法转换的公式，脚本会提示先转写。页眉页脚、脚注、自动编号和扫描页请另行核对。缺字检查只检查成功提取的文字。

## 本地运行

以下面向希望检查具体步骤的开发者。普通使用直接复制上面的提示词。首次建库从仓库根目录启动，路径替换为仓库外的私有工作目录。Agent 负责[标注和核对](skills/personal-handwriting/references/workflow.md)，可重复传入多个 `--capture`。

```sh
python -B skills/personal-handwriting/scripts/bootstrap.py capture --photo ../work/page.jpg --spec ../work/page.json --out ../work/cap1
python -B skills/personal-handwriting/scripts/bootstrap.py onboard --capture ../work/cap1 --out ../work/v1
```

上述示例生成 `v1/profile` 和 `v1/proof`。只有已授权新建时才给 `onboard` 加上 `--create-private OWNER/my-handwriting`。已生成的字库可以单独 [部署](skills/personal-handwriting/references/workflow.md)，无需重新推理。

## 隐私与部署

- 只使用本人或已获明确授权的笔迹。若使用云端代理，上传图片之前先了解该服务如何处理附件。
- 原照片、正文、字库和模型请保存在公开仓库之外。不要把你的字库提交到本项目、公开分支或 Issue。
- [忽略规则](.gitignore) 覆盖常见的原图、文档、字库、模型和本地工作目录。已被 Git 跟踪的文件仍会提交。推送前用 `git diff --cached --name-only` 核对待提交的文件。
- 私库部署需要已登录的 GitHub CLI。完整字库可直接预演，已核对的亲笔小字库可用 `--allow-partial` 预演。小字库不会覆盖远端完整库。脚本仅在明确确认后写入本人名下的私有仓库。部署内容包括可复用的字形和运行代码。即使删除文件，历史提交也可能保留字形。
- 手机或其他设备需要能访问该私库并运行 Python 的环境。使用已有字库时无需再次运行模型。

## 运行测试

安装 [基础依赖](skills/personal-handwriting/requirements.txt) 后，在仓库根目录运行 `python -B -m unittest discover -s tests -v`。测试使用临时生成的几何笔画和文档，覆盖采集、建库、缺字检查、文档导入、分页、打包与离线部署预演。测试不需要个人笔迹、模型权重或 GitHub 凭据。

## 复用与许可

本项目的原创代码使用 [MIT 许可证](LICENSE)。独立分发的 Skill 也包含许可证。第三方代码保留各自的许可声明，用户提供的笔迹和本地字库不随项目分发。

- 照片处理和补写表复用 [Elizhng/personal-handwriting](https://github.com/Elizhng/personal-handwriting/tree/82317b1908d8f8805d5bbcc7141effc5ae777c90) 的部分代码，附 [MIT 许可](skills/personal-handwriting/references/Elizhng-MIT.txt)。
- 扩字采用 [dailenson/SDT](https://github.com/dailenson/SDT/tree/ba1da572c5c9947a192672e7de639987b878603f) 的推理模块，附 [SDT 和 PyTorch 许可声明](skills/personal-handwriting/scripts/sdt_core/LICENSE)。模型权重、训练数据和模板均未随仓库分发。
