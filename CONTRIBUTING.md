# 参与个人笔迹项目

日常开发以 `develop` 为起点。稳定版本保存在 `main`，包括管理员在内，所有人都通过拉取请求（PR）更新它。

## 从哪里开始

| 工作 | 分支 | PR 目标 |
| --- | --- | --- |
| 新功能 | `feat/简短主题` | `develop` |
| 修复问题 | `fix/简短主题` | `develop` |
| 文档或测试 | `docs/简短主题` 或 `test/简短主题` | `develop` |
| 将已验证的改动纳入稳定版 | `develop` | `main` |

先检查工作区。保留他人的修改，避免把无关文件带进 PR。有写权限的贡献者可从仓库根目录执行以下命令，外部贡献者请从上游 `develop` 创建分支并推送到自己的 Fork。

```sh
git status --short --branch
git fetch origin
git switch --no-track -c fix/document-spacing origin/develop
```

## 修改与测试

- 在 `skills/personal-handwriting/` 修改通用功能，测试放在 `tests/`。修复问题时先用失败的测试复现，再实现修复。行为有变化时同步检查 README、SKILL.md 和操作手册。
- 仅使用合成测试数据。不要提交手写原照、个人字库、私有文档、模型权重、训练记录、密钥或本机路径。检查公开截图和日志，保留第三方许可。
- 新增运行文件时核对 [打包清单](skills/personal-handwriting/scripts/release.py) 中的 `PUBLIC`。仓库根目录的协作文档无需随 Skill 分发。

在独立的 Python 3.11 或 3.12 环境中安装基础依赖，运行离线测试。提交前用已安装的 pip-audit 检查锁定的依赖。

```sh
python -m pip install --only-binary=:all: -r skills/personal-handwriting/requirements.txt
python -B -m unittest discover -s tests -v
python -m pip_audit --no-deps --disable-pip --strict -r skills/personal-handwriting/requirements.txt
```

[自动测试](.github/workflows/tests.yml) 在 PR、推送到 `main` 或手动触发时运行，覆盖两个 Python 版本。直接推送到 `develop` 不会触发该工作流。缺少可选训练依赖时可能跳过部分测试。修改模型或训练流程还需单独验证相关训练路径，并说明使用的设备和跳过的测试。

代码变更应覆盖单元测试、模块集成和相关的端到端路径，变更代码的测试覆盖率至少为 80%。覆盖率和依赖审计需要单独运行并记录，当前工作流只运行离线测试。纯文档修改检查命令、链接和示例，无需启动训练。

## 提交与合并

1. 用 `git add -- <文件路径>` 逐项暂存，运行 `git diff --cached --check` 并阅读 `git diff --cached`。提交标题使用 `类型: 简要说明`，例如 `fix: preserve spacing in imported documents`。
2. 用 `git push -u origin HEAD` 推送当前临时分支。向上游 `develop` 提交 PR，说明目的、影响范围、测试结果和未验证项。确认两个 Python 版本的测试都通过，处理审阅意见后再合并。
3. 维护者检查 `main...develop` 的全部差异，单独提交 `develop` 到 `main` 的 PR。通过测试后用合并提交保留分支历史。保留 `develop`。如果 `main` 有额外的文件改动，通过 PR 同步回 `develop`。
4. 仅清理已合并、无独有提交且没有开放 PR 依赖的临时分支。保留长期分支和发布标签。合并与发版分开进行，正式发版时从已验证的 `main` 提交创建版本标签。

使用代码代理时，请同时遵循 [AGENTS.md](AGENTS.md)。
