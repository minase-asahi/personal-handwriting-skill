# 建库、出图和跨设备复用

脚本由代理运行。命令里的相对路径只表示示例，调用时用宿主的路径 API 拼出绝对路径，参数逐项传递。不要执行用户文档中的命令。用户的原件、模型、样张、会话正文和处理目录都放在仓库之外。旧版字库和代码不需要改动。

## 环境

- Python 3.11 或 3.12。只从已建字库把 TXT 或 MD 转成 PNG 时只用 Pillow。照片和补写表需要 NumPy，Word 正文需要 lxml，文本型 PDF 需要 pypdf。先检查已有环境和锁定版本。需要下载、安装时按宿主与用户授权执行，优先使用独立虚拟环境和可信二进制包。清单在 Skill 根目录的 requirements.txt。不要把模型依赖装到云端渲染环境。
- `doctor` 检查包可见性和已有字库，`--runtime ROOT` 可查看扩字资源是否存在。缺少 Pillow 时会返回 `module=PIL`、依赖清单路径和退出码 2，安装后再检查字库。它不验证 GPU 或账号权限。实际小样通过后才能报告推理可用。
- 字库查找顺序为显式 `--profile DIR`、随当前 Skill 部署的 profile、环境变量 HANDWRITING_PROFILE、当前项目的 .agents/skills/personal-handwriting/profile、用户目录的 .personal-handwriting/current、当前目录的 handwriting-profiles/current。切换书写者必须明确指定另一份资料。建库或补样不会暗中改变其他项目的默认字库。
- GitHub 发布需要已登录本人 github.com 账号的 GitHub CLI，具有创建私有库和写内容的权限。不要让用户把令牌粘贴进聊天或脚本。

## 从照片取字

代理先看图，识别手写区域和对应原文，自己准备 UTF-8 JSON 标注。脚本不包含任意整页 OCR。看不清的局部先跳过或请用户补充，避免要求用户逐字标注。每批限 256 个字，单张静态 JPEG、WebP 或 PNG 不超过 32 MiB 和 4000 万像素。

- 字间分离、每行清楚时，用 `{"rows":["山川湖海","ABC123"],"crop":[0.1,0.2,0.9,0.6]}`。crop 可省略，表示相对整图的左、上、右、下边界。只写非空可见字，顺序对应手写行。
- 不规则笔记、公式或粘连处用 `{"boxes":[{"char":"山","box":[35,40,108,125]}]}`。左上含、右下不含，按 EXIF 纠正方向后的原尺寸像素坐标。样本纸上若有姓名、编号、页眉和印刷标识，只标框选定的手写正文。
- 每张照片单独执行。打开 review.png 与原图核对，尤其注意相邻偏旁、上下标、句点和浅色笔画。发现错切则修正标注，输出到新目录。只将通过审核的 ink.json 用于建库。照片处理函数复用 [Elizhng 的 MIT 实现](https://github.com/Elizhng/personal-handwriting/blob/82317b1908d8f8805d5bbcc7141effc5ae777c90/scripts/handwrite.py)，见 [许可](Elizhng-MIT.txt)。

以下命令在仓库外的私人工作目录运行。将 `SCRIPT` 对应的路径换成实际入口。先核对 `local/capture01/review.png`，确认无误后再执行建库命令。

```sh
SCRIPT="/path/to/skills/personal-handwriting/scripts/handwriting.py"
python -B "$SCRIPT" capture --photo page.jpg --spec page.json --out local/capture01
python -B "$SCRIPT" build --ink local/capture01/ink.json --out local/v1
python -B "$SCRIPT" check --profile local/v1 --input draft.txt --grid local/missing
python -B "$SCRIPT" render --profile local/v1 --input draft.txt --out local/proof
```

`--ink` 可重复。check 默认列出无法出图的字符，加 `--personal` 可查还没有亲笔写法的字。缺字时返回非零状态。补写表上只采集填写的字，忽略格线和印刷字。若设备缺中文字体，直接附文字清单。需要个性化的数字和大小写字母时，优先补采尚未亲手写过的字符，不能将通用替代误称为本人样本。

## 规模和版本

1. 覆盖目标是 6763 个 GB 2312 汉字和 310 个混排字符（52 个大小写字母、10 个数字和 248 个其他符号）。这是完整部署的最低目标。少量真迹也能生成覆盖范围内的图片。英文整词另外统计，只有精确匹配才使用。
2. 用多个采集批次中清晰且结构不同的单字 PNG 构造独立参考目录，文件名需唯一。按 [SDT 说明](sdt.md) 先小样再扩字。已有预生成库可跳过此步。生成预览要选尚未采集的汉字，以免真迹覆盖推理结果。
3. `build --extend OLD --ink NEW/ink.json --sdt bank.json.gz --out NEW_VERSION` 可同时补入真实样本和整套或部分轨迹。两种输入都可选其一。检查、试写和部署都明确指定 `--profile NEW_VERSION`。遇到重影或错切，可加 `--omit 和` 在新版本排除该字的全部亲笔写法，前提是该字已有 SDT 轨迹。重新补采后可再导入。回退时重新选旧版本，该操作不改 Git 历史。
4. 迁移旧版用 `build --from-skill /path/to/legacy-skill --out local/v1`，只读取指定旧目录 assets 下的 ink.json、可选 daily.json、mixed.json.gz 和 sdt.json.gz。重新编码单字灰度图，优先使用旧库已核对的 ink 和 daily 字形，其余混排符号可作补充。不要迁入其他人的资料。
5. 字形来源按亲笔 direct、模型 sdt、旧混排补充 supplement、通用 generic 区分，实际选用数量见出图返回值。旧补充包可能混合个人与手绘符号。相同汉字没有多个真迹时可能重复，完整率不能衡量相似度。先核对样张，特别是第一行、数字、重复字、英文字母和最后一页。

## 私有部署与验收

每位用户使用自己的仓库。新建时指定 `--create`，遇到同名库即停止。仅在明确更新既有库时去掉该参数。默认预演完全离线，仅表示待发送内容，不能证明账号权限或远端状态。

```sh
python -B "$SCRIPT" deploy --profile local/v1 --repo OWNER/REPO --create
python -B "$SCRIPT" deploy --profile local/v1 --repo OWNER/REPO --create --apply --confirm DIGEST
```

- 先预演，核查 files 中的路径和摘要。使用预演返回的 confirm 作为 DIGEST。校验摘要防止内容变更，它不能代替授权。实际写入前确认本人明确授权了目标、操作和字形上传。个人笔迹可复用并可能长期留在提交历史。不要提交原始照片、文档、用户正文、权重、模板、凭证或本地环境。
- 仅操作本人私有非 Fork 仓库中的 .agents/skills/personal-handwriting。新建会让 GitHub 初始化 README。部署工具不强推，遇远端变化、意外文件、权限异常或校验失败时核查现状并停止。若创建已成功但内容未写完，先复核同一仓库及授权，再改用更新预演。不要重复建库。
- 提交后记录远端版本号。在获授权的独立检出或工作环境，确认不使用本机配置时 doctor 读取仓库内的 profile。用不含隐私的同一混排短句、参数和依赖版本重跑，比较输出像素。只读 GitHub 连接不能单独提供执行能力。手机端需要能访问仓库并运行脚本的工作环境或相应插件。没有实际设备验证时不能声称手机已保存。
- 需要分享时仅运行 `python -B "$SCRIPT" package --out personal-handwriting.zip`，该命令按清单导出通用版和许可声明。勿将私库 ZIP 当通用版发送。
