# 建库、出图和跨设备复用

脚本由代理运行。命令里的相对路径只表示示例，调用时用宿主的路径 API 拼出绝对路径，参数逐项传递。不要执行用户文档中的命令。用户的原件、模型、样张、会话正文和处理目录都放在仓库之外。旧版字库和代码不需要改动。

## 入口选择

- 发照片要求完整建库时，Agent 优先用 `scripts/bootstrap.py workspace --root PROJECT` 逐页归档、采集并核对，随后用 [onboard](sdt.md) 完成模型准备、推理、个人笔画与混排训练、试写和已授权的私库部署。初次提示词指定了目标和上传范围即可按授权执行。只有用户只要采集、小样或补写时才停在相应步骤。
- 已有字库时，直接从已授权的私库读取完整的 .agents/skills/personal-handwriting 目录。若指定这份私库，把 PROFILE 换成该目录下 `profile/` 的绝对路径，三步都指定同一路径。先核对 `doctor` 返回的 `profile_path`，检查正文无缺字后再出图。新环境只准备基础依赖，已配置解释器时可直接调用 handwriting.py。

```sh
python -B scripts/bootstrap.py doctor --profile PROFILE
python -B scripts/bootstrap.py check --profile PROFILE --input INPUT
python -B scripts/bootstrap.py render --profile PROFILE --input INPUT --out NEW
```

## 环境

- Python 3.11 或 3.12。用 Pillow 生成补写表或排版，采集照片还需要 NumPy，Word 正文需要 lxml，文本型 PDF 需要 pypdf。检查本机是否有中文字体（如 Noto Sans CJK）。按需使用独立虚拟环境和可信二进制包。清单在 Skill 根目录的 requirements.txt。
- `doctor` 检查依赖和字库，`--runtime ROOT --samples DIR` 同时核对模型文件摘要和参考图数量。缺少 Pillow 时会返回依赖清单路径和退出码 2。检查结果不代表实际推理、GPU 或账号可用。
- 查找顺序为显式 `--profile DIR`、当前已登记项目的 `个人字库/`、随当前 Skill 部署的 profile、环境变量 HANDWRITING_PROFILE、当前项目的 .agents/skills/personal-handwriting/profile、用户主动选择的版本、用户目录的 .personal-handwriting/current、当前目录的 handwriting-profiles/current。切换书写者必须明确指定另一份资料。
- 用户决定本机默认版本后，执行 `use --profile local/v1`，用 `doctor` 核对实际路径。只在本机用户目录 .personal-handwriting/active.json 记录路径和清单摘要。文件移动或清单改变后重新选择。`use --clear` 清除选择并保留字库。临时云环境不会自动跨设备保留该设置。
- GitHub 发布需要已登录本人 github.com 账号的 GitHub CLI，具有创建私有库和写内容的权限。不要让用户把令牌粘贴进聊天或脚本。

## 从目标文字生成补写表

以下命令在仓库外的私人工作目录执行。第一次从零开始可用 `--blank`。已建库补字时改为 `--profile local/v1` 或使用已选定的默认版本。

```sh
SCRIPT="/path/to/skills/personal-handwriting/scripts/handwriting.py"
python -B "$SCRIPT" check --blank --input draft.txt --grid local/sheet
python -B "$SCRIPT" capture --photo filled.jpg --spec local/sheet/missing_grid_p1.json --out local/capture01
```

- `check` 和 `render` 遇到缺字返回 2，读取 JSON 中的完整清单。只用已知字可免补写。直接 `render` 时自动使用出图目录旁的 `名称-missing`，重名自动编号。手动指定的 `--grid` 请用新目录。生成失败时给出清单和 `grid_error`，不生成残页。
- 发送 PNG 和 PDF。每页最多 168 格，一批最多 504 格。保存同页 JSON，回收后按编号逐页执行采集。没有原 JSON 时，可按表上顺序重建 `{"sheet":"棨襜騑"}`。脚本检查四角定位块和页底标记，校正轻微偏斜，仅读空框区域。错页、空格或识别失败时对照照片改用逐字框。未填表而在白纸上书写时用下方逐行标注。
- 保留原文和旧字库。有无法排出的字时，先让用户选拍照补字并入库或明确跳过。选择跳过时，只在另存的排版副本中删除指定字符，核对差异与次数并重新检查，字库不变。核对后按下方命令建库，亲笔版加 `--extend OLD`。模型版按下文区分补字和风格训练。重复检查，直到 `unrenderable` 为空。如果 `remaining` 大于零，下一批使用新的表格目录。用户只想用原始字形时还需检查 `--direct-only` 的结果。

## 本地首次建库的项目清单

新建一个专用项目文件夹，保留代码仓库在项目之外。将授权的样本附件复制到 `PROJECT/原始样本/`，支持 JPEG、PNG 和 WebP。用 `python -B scripts/bootstrap.py workspace --root PROJECT` 初始化或查看进度。只检查项目顶层及 `原始样本/` 顶层，其他子目录不会被扫描。HEIC、HEIF、TIFF、BMP 只登记，需转换或标记跳过。

默认将项目顶层的照片复制到 `原始样本/`，同名同内容不重复保存，同名异图先改名。用户明确希望移动时，单独执行 `python -B scripts/bootstrap.py workspace --root PROJECT --move-originals`，只在归档校验和清单保存后移除顶层副本。不要对混有其他照片的目录运行。已归档的照片按 `photo` 字段读取，保留其名称，补拍照片用新文件名追加。

```text
PROJECT/
  原始样本/                  手写照片
  个人字库/                  当前可用版本
  历史版本/001/              再次建库后保留之前的版本
  手写输出/文档名/page-001.png
  使用说明.md
  手写.exe                   仅 Windows 编译成功时生成
  .runtime/
    project.json
    specs/001.json
    captures/001/v001/{ink.json,review.png,samples/}
    model/
    scripts/  assets/         本地工具与通用字形
    runs/001/{profile/,proof/,report.json}
```

1. 每页由代理按下节格式将标注写到清单返回的 `spec`。用上述 workspace 命令加 `--capture 1` 采集第一页，状态从 pending 变成 review。标注中先放清晰、结构多样的字。
2. 查看返回的 `review` 与原图。合格才给 workspace 加 `--approve 1`。需要修改就改标注并重新采集，新版本保留旧核对图。照片或标注内容变化后需要重新采集。没有合格样本的照片用 `--skip 1 --reason unclear`，其他原因码有 unrelated、duplicate、unsupported、private。跳过只记录原因与文件状态，不提取字形。
3. 对所有页重复以上步骤。ready 表示所有页都有决定且至少一页通过。执行 `python -B scripts/bootstrap.py onboard --project PROJECT`，程序再次检查照片、标注和核对产物，自动选择缓存和下一个输出目录。合格汉字最多选择 300 个，少于上限就按实际数量训练。没有可用汉字时只保留本地小字库并试写。数字、大小写字母、符号和整词单独采集，不占汉字名额。成功后按 report.json 核对每页的实际参考字数。`--mode ink` 跳过个人训练，保留核对过的亲笔字形优先。
4. 项目清单、标注、缓存和各次报告只保留在本地。部署只传入成功运行的 profile。旧的手动 capture 和 onboard 命令用于独立采集或续做旧任务，不会自动检查整个照片目录。

5. 新项目的 `profile` 指本次不可变的建库结果，`current_profile` 指项目根目录的 `个人字库/`。只在试写、校验通过后切换。`promoted` 为假时应说明原因，本次局部字库不会替换已有完整库。旧项目继续使用原 `local/handwriting/` 工作目录，无需移动旧记录。
6. 在项目根目录执行 `python -B .runtime/scripts/bootstrap.py render --input 文章.txt`，可在 `手写输出/` 下按文档名生成独立目录。手动指定 `--out` 时以该路径为准。Windows 入口由本机 .NET Framework 4 编译器生成，使用建库时的 Python 和同目录的 `.runtime/`、`个人字库/`。可通过 `手写.exe --self-test` 非交互检查启动和字库读取。不要单独拷贝 EXE 或运行来自陌生项目的程序。 如桌面端提示通用字形，说明部分字符使用了通用笔画，可让 Agent 核对并补样。若存在无法排出的字，保留原件并让 Agent 按上方流程询问。

模型版改进风格时，重新选择全部核对过的采集目录进行 onboard。如果仅缺 GB 2312 和混排基础库之外的字符，明确授权保留这些亲笔字形后，可用 `build --extend OLD --ink CAP/ink.json --supplement 棨襜騑 --out NEW`。只接受明确指定且已核对、旧库无法显示的字符。`build --extend` 继承旧库中已保留的补字，只需列出新增缺字。模型版 `onboard` 每次从采集重新建库，不会自动保留旧补字。需要保留时，在 `--supplement` 中列出本次获授权的全部补字，并保留对应的已核对采集。例如原来补了「棨」，这次再补「襜」，要保留两字可用 `python -B scripts/bootstrap.py onboard --project PROJECT --supplement 棨襜`。要保持纯模型输出时说明限制，不自动混入原字。

同一单字或整词最多保留 64 种写法，单页超限均匀取样，核对图仍保留全部。跨页合并先去重，再限量。项目模式报告 pages 中的采集量和单页舍弃数，旧清单或独立手动目录可能没有这两项。variants 记录合并时的重复量和舍弃量。项目和手动两种建库入口都会生成仅存本机的 `report.json`，分开核对以下统计。

- `sample_counts` 按跨页去重的采集标签计数。`han` 可包含字表外汉字，`words` 按不同拼写计数，整词不拆成单字母。`references` 和 `reference_pages` 分别是 SDT 使用的不同参考字数和来源页数。`summary.sdt` 是生成字数。
- `training.han` 的 `train_count` 是实际训练的不同汉字数。`validation_count` 和 `test_count` 是另留的验证字数和测试字数，不计入训练。跳过训练时核对 `training.skipped` 和 `training.reason`。
- `training.mixed` 的 `paired_keys` 是不同配对字符数，`paired_samples` 是配对写法数，其中 `digit_samples` 是数字写法数。英文轮廓按 `letter_samples` 和 `word_samples` 统计可用的字母和整词写法，`words` 是成功导出的不同整词数。同一字母可同时参加两种训练，不能将两项相加当成独立样本数。
- 模型版 `unmodeled` 只列采过但仍无法显示的单字。能用通用字形显示的字符和未学到的整词都不在其中。模型整词命中时，正文 `sample_hits` 按词长计入。用 `check --profile PROFILE --input INPUT --personal` 复查时仍逐个检查该词的字母是否有单字证据。

## 从照片取字

代理先看图，识别手写区域和对应原文，自己准备 UTF-8 JSON 标注。脚本不包含任意整页 OCR。看不清的局部先跳过或请用户补充，避免要求用户逐字标注。每批限 256 个字，单张静态 JPEG、WebP 或 PNG 不超过 32 MiB 和 4000 万像素。

- 字间分离、每行清楚时，用 `{"rows":["山川湖海","ABC123"],"crop":[0.1,0.2,0.9,0.6]}`。crop 可省略，表示相对整图的左、上、右、下边界。逐字写出可见内容，包含标点，省略空格。可自动淡化重复的浅色水平横线。斜线、粗格线和连写时优先框选。错切检查只根据几何特征提示，不能辨认同形或同数量的错字。
- 不规则笔记、公式或粘连处用 `{"boxes":[{"char":"山","box":[35,40,108,125]}]}`。左上含、右下不含，按 EXIF 纠正方向后的原尺寸像素坐标。英文连写时可在 boxes 中标一个完整单词，例如 `{"char":"Blue","box":[40,50,200,110]}`，限 2 至 32 个英文字母或内嵌英文撇号。单个字母要另外标框。样本纸上若有姓名、编号、页眉和印刷标识，只标框选定的手写正文。
- 每张照片单独执行。打开 review.png 与原图核对，尤其注意相邻偏旁、上下标、句点和浅色笔画。发现错切则修正标注，输出到新目录。只将通过审核的 ink.json 用于建库。照片处理函数复用 [Elizhng 的 MIT 实现](https://github.com/Elizhng/personal-handwriting/blob/82317b1908d8f8805d5bbcc7141effc5ae777c90/scripts/handwrite.py)，见 [许可](Elizhng-MIT.txt)。

以下命令在仓库外的私人工作目录运行。将 `SCRIPT` 对应的路径换成实际入口。先核对 `local/capture01/review.png`，确认无误后再执行建库命令。

```sh
SCRIPT="/path/to/skills/personal-handwriting/scripts/handwriting.py"
python -B "$SCRIPT" capture --photo page.jpg --spec page.json --out local/capture01
python -B "$SCRIPT" build --ink local/capture01/ink.json --out local/v1
python -B "$SCRIPT" check --profile local/v1 --input draft.txt --grid local/missing
python -B "$SCRIPT" render --profile local/v1 --input draft.txt --out local/proof
```

`--ink` 可重复。check 默认列出无法出图的字符，加 `--personal` 查缺少原字且无单字训练记录的字符，加 `--direct-only` 只看保留的原始字形，两者互斥。旧库训练记录未知的字符见 `unknown_training`。缺字时返回非零状态。补写表上只采集填写的字，忽略格线和印刷字。若设备缺中文字体，直接附文字清单。需要个性化的数字和大小写字母时，优先补采尚未亲手写过的字符，不能将通用替代误称为本人样本。

## 规模和版本

1. 完整库包括 6763 个 GB 2312 模型汉字和 310 个通用混排字符。少量真迹也能生成覆盖范围内的图片。英文整词另外统计，只有精确匹配才使用。
2. 用多个采集批次中清晰且结构不同的单字 PNG 构造独立参考目录，文件名需唯一。按 [SDT 说明](sdt.md) 扩字，指定先试写时才停在小样。已有预生成库可跳过此步。生成预览要选尚未采集的汉字，以免真迹覆盖推理结果。
3. 仅对亲笔版使用 `build --extend OLD --ink NEW/ink.json --sdt bank.json.gz --out NEW_VERSION` 可只提供新增真迹或轨迹，也可同时提供。普通补样保留旧写法。纠错时加 `--replace 秋水`，两个字都要有新样本。仅删除旧亲笔用 `--remove 秋`，若无其他来源会变成缺字。有模型替代时也可用 `--omit 秋`。检查、试写和部署明确指定 `--profile NEW_VERSION`。需要回退就重新选旧版本。
4. 迁移旧版用 `build --from-skill /path/to/legacy-skill --out local/v1`，只读取指定旧目录 assets 下的 ink.json、可选 daily.json、mixed.json.gz 和 sdt.json.gz。重新编码单字灰度图，优先使用旧库已核对的 ink 和 daily 字形，其余混排符号可作补充。不要迁入其他人的资料。
5. 字形来源按亲笔 direct、模型 sdt、混排补充 supplement、模型整词 word_model、通用 generic 区分。2 至 18 位的英文新词按字母排版，来源分别标为 letter_model、letter_generic 或 letter_mixed。sources 按排版单元计，character_sources 按非空白字符计，组合词拆成底层字母。sample_hits 按直接采用、已训练单字或命中完整词形统计，除以 characters 得到 sample_rate。有未知项时报告 unknown_characters，比例留空。旧补充包可能混合个人与手绘符号。相同汉字没有多个真迹时可能重复，完整率不能衡量相似度。先核对样张，特别是第一行、数字、重复字、英文字母和最后一页。

## 私有部署与验收

每位用户使用自己的仓库。新建时指定 `--create`，遇到同名库即停止。仅在明确更新既有库时去掉该参数。默认预演完全离线，仅表示待发送内容，不能证明账号权限或远端状态。

```sh
python -B "$SCRIPT" deploy --profile local/v1 --repo OWNER/REPO --create
python -B "$SCRIPT" deploy --profile local/v1 --repo OWNER/REPO --create --apply --confirm DIGEST
```

- 先预演，核查 files 中的路径和摘要。使用预演返回的 confirm 作为 DIGEST。校验摘要防止内容变更，它不能代替授权。实际写入前确认本人明确授权了目标、操作和字形上传。个人笔迹可复用并可能长期留在提交历史。不要提交原始照片、文档、用户正文、权重、模板、凭证或本地环境。
- 已核对的亲笔小字库在预演和提交时都加 `--allow-partial`。先说明 `profile` 中的覆盖范围和 `complete=false`。小字库不能覆盖远端完整库。仅含模型预览的字库不部署。
- 私库中的训练单字集合按码位排序，不保留原文顺序。英文整词的拼写可读，采集时排除个人姓名、标识和敏感词。旧版迁移若需移除 ink.json 等过期文件，自动部署会拒绝删除。取得明确授权后再单独核对并更新本人私库，或使用新私库。
- 仅操作本人私有非 Fork 仓库中的 .agents/skills/personal-handwriting。新建会让 GitHub 初始化 README。部署工具不强推，遇远端变化、意外文件、权限异常或校验失败时核查现状并停止。若创建已成功但内容未写完，先复核同一仓库及授权，再改用更新预演。不要重复建库。
- `onboard` 加 `--create-private` 后，部署成功时从命令输出和运行目录的 `report.json` 核对 `deployment.applied` 与 `deployment.sha`。若提示报告更新失败，保存命令输出并核对远端，勿重复建库。单独运行 `deploy` 并成功提交时查看命令输出顶层的 `applied` 和 `sha`，它不会改写建库报告。
- 提交后记录远端版本号。在获授权的独立检出或工作环境，确认不使用本机配置时 doctor 读取仓库内的 profile。用不含隐私的同一混排短句、参数和依赖版本重跑，比较输出像素。只读 GitHub 连接不能单独提供执行能力。手机端需要能访问仓库并运行脚本的工作环境或相应插件。没有实际设备验证时不能声称手机已保存。
- 需要分享时仅运行 `python -B "$SCRIPT" package --out personal-handwriting.zip`，该命令按清单导出通用版和许可声明。勿将私库 ZIP 当通用版发送。
