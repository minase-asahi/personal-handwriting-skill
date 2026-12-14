# Personal Handwriting · 个人笔迹

把自己的手写照片做成可复用的字库，再将文字、Word 或带文字层的 PDF 排成手写 PNG。建库、补字、出图和可选的 GitHub 私库部署共用一个 [Agent Skill](skills/personal-handwriting/SKILL.md)。

![落霞与孤鹜齐飞，秋水共长天一色。](docs/images/tengwangge.png)

*王勃《滕王阁序》节选。公开版从样图中采集了这 14 个汉字，再配上通用标点，排成上面这一行。*

**这个公开仓库只提供工具和 310 个通用混排字符。** 你的笔迹由你提供，建好的字库应留在本地或自己的私有仓库里。

建库或补字完成后，代理会用新字库写一小段话，在当前对话里展示手写样张并附上 PNG。你可以指定试写内容。样张不会提交到仓库。

## 第一次使用

把这个仓库的链接和下面这句话发给能查看图片、读写文件和运行 Python 的电脑代理。

> 请把仓库里的 `skills/personal-handwriting` 作为一个 Skill 使用。先检查环境和字库。按我给的正文生成一张采样纸，重复的字只写一次。收到我的照片后，先给我看切字核对图，确认后建库并按原文试写。只在本地处理。

也可以下载仓库，将 [personal-handwriting](skills/personal-handwriting/SKILL.md) 所在的整个文件夹放到代理的技能目录。若代理没有自动发现技能，请让它直接读取该目录的 `SKILL.md`。仅能浏览 GitHub 文件的对话环境无法运行出图脚本。

1. **给出想写的文字，或直接发已有笔迹。** 没有字库也能拿到采样纸。用黑笔写，尽量正对纸面拍照，先遮住姓名、证件号和签名。
2. **核对字形。** 代理对照原图转写或标框，脚本切字并生成 `review.png`。剔除涂改、缺笔和错切的字。只用已采集的字即可试写。
3. **按需扩字。** 选取 15 至 64 张清晰的单个汉字作为参考，用 [SDT](skills/personal-handwriting/references/sdt.md) 先试写几个未采集的字。确认风格后，可生成 6,763 个 GB 2312 汉字。模型权重和字形模板需另行准备。
4. **日常出图。** 已建字库可离线渲染，无需 GPU。可以让代理在这台设备上记住你选定的版本。补写或纠错后仍保留旧库。

## 遇到缺字怎么办

程序按首次出现的顺序列出缺字，自动生成 A4 补写表（PNG 和 PDF）。写完拍照发回，核对后补入新版本，再用原文复查。缺字时整篇暂停，不改原文、不跳字，也不会拿印刷体填空。

- **只缺几个字**，可以直接在白纸上按顺序各写一次，字间多留一点空白。使用打印表时写在空框里，拍照保留四角黑块。
- **缺很多常用汉字**，有模型和足够样本时可先让代理试写，确认后再扩充。模型字表外的字仍需亲笔补写。例如《滕王阁序》里的「棨、襜、騑」。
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

建议使用 Python 3.11 或 3.12，在独立虚拟环境中从仓库根目录运行。先检查 [依赖清单](skills/personal-handwriting/requirements.txt)。

```sh
python -m pip install --only-binary=:all: -r skills/personal-handwriting/requirements.txt
python -B skills/personal-handwriting/scripts/handwriting.py doctor
```

初次检查显示 `profile` 为空是正常的。若 Pillow 未安装，`doctor` 会返回依赖清单路径和错误提示。采集、字库路径、缺字检查和部署命令见 [操作手册](skills/personal-handwriting/references/workflow.md)。SDT 扩字需要额外的 [推理环境和资源](skills/personal-handwriting/references/sdt.md)。

## 隐私与部署

- 只使用本人或已获明确授权的笔迹。若使用云端代理，上传图片之前先了解该服务如何处理附件。
- 原照片、正文、字库和模型请保存在公开仓库之外。不要把你的字库提交到本项目、公开分支或 Issue。
- [忽略规则](.gitignore) 覆盖常见的原图、文档、字库、模型和本地工作目录。已被 Git 跟踪的文件仍会提交。推送前用 `git diff --cached --name-only` 核对待提交的文件。
- 私库部署需要已登录的 GitHub CLI。完整字库可直接预演，已核对的亲笔小字库可用 `--allow-partial` 预演。小字库不会覆盖远端完整库。脚本仅在明确确认后写入本人名下的私有仓库。部署内容包括可复用的字形和运行代码。即使删除文件，历史提交也可能保留字形。
- 手机或其他设备需要能访问该私库并运行 Python 的环境。使用已有字库时无需再次运行模型。

## 运行测试

安装上面的依赖后，在仓库根目录运行 `python -B -m unittest discover -s tests -v`。测试使用临时生成的几何笔画和文档，覆盖采集、建库、缺字检查、文档导入、分页、打包与离线部署预演。测试不需要个人笔迹、模型权重或 GitHub 凭据。

## 复用与许可

本项目的原创代码使用 [MIT 许可证](LICENSE)。独立分发的 Skill 也包含许可证。第三方代码保留各自的许可声明，用户提供的笔迹和本地字库不随项目分发。

- 照片处理和补写表复用 [Elizhng/personal-handwriting](https://github.com/Elizhng/personal-handwriting/tree/82317b1908d8f8805d5bbcc7141effc5ae777c90) 的部分代码，附 [MIT 许可](skills/personal-handwriting/references/Elizhng-MIT.txt)。
- 扩字采用 [dailenson/SDT](https://github.com/dailenson/SDT/tree/ba1da572c5c9947a192672e7de639987b878603f) 的推理模块，附 [SDT 和 PyTorch 许可声明](skills/personal-handwriting/scripts/sdt_core/LICENSE)。模型权重、训练数据和模板均未随仓库分发。
