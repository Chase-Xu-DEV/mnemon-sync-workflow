# 安装和换机

[返回首页](README.md) · [日常使用和排错](WORKFLOW.md)

只在你信任的电脑上操作。先备份现有 Mnemon 数据，再退出可能访问它的客户端。首台电脑需要已经有可用的 `shared` 库，第二台电脑应在首次打开该库**之前**接入。不要将这套程序与另一套同步程序同时用于同一份数据。

## 1. 每台电脑准备一次

安装 Python 3.12、Git、curl、Mnemon 1.0.0。macOS 需要系统 Git 和钥匙串，Windows 需要 Git for Windows、Git Credential Manager 和 PowerShell。浏览器中将此源码仓库下载并解压，或克隆仓库。终端切换到有 `setup.py` 的目录。

macOS 使用 zsh 或 bash。

```sh
umask 077
python3.12 -m venv "$HOME/.mnemon-sync/venv"
source "$HOME/.mnemon-sync/venv/bin/activate"
python -m pip install -r requirements.txt
mnemon --version
```

Windows 使用 PowerShell。下文命令里的 `python` 在当前窗口指向刚创建的虚拟环境，无需更改脚本执行策略。

```powershell
py -3.12 -m venv "$HOME\.mnemon-sync\venv"
$env:Path = "$HOME\.mnemon-sync\venv\Scripts;$env:Path"
python -m pip install -r requirements.txt
mnemon --version
```

重新打开终端时，回到源码目录，在 Mac 重新执行 `source` 那一行，在 Windows 重新执行 `$env:Path` 那一行。可以先执行 `python -I -B test_merge.py`，最后应看到 `ALL TESTS PASSED`。

## 2. 首台电脑建立同步

在 Gitee 手动创建**空的私有仓库**。不要初始化 README、许可证或分支。确认自己有写入 `main` 的权限。下文将 `OWNER`、`REPO`、`USERNAME` 替换为实际仓库所有者、仓库名和登录用户名。禁止将密码或令牌放在 URL 中。

1. 确认要同步的全部内容都可以放入加密备份，库路径为 `~/.mnemon/data/shared/mnemon.db`。首次上传会包含数据库内的操作日志、删除标记等内容。
2. 执行 `python -I -B setup.py keygen`。只执行一次。把生成的 `~/.mnemon-sync/transfer.key` 离线备份到安全位置，确保其他人无法访问。
3. 核对仓库地址后执行下方命令。只在 Git 的凭据提示中登录。完成后应能看到三个桌面按钮。

```sh
python -I -B setup.py init https://gitee.com/OWNER/REPO.git USERNAME
python -I -B client.py status
```

## 3. 另一台电脑加入

在旧电脑完成一次同步。在新机完成第 1 步，通过受保护的离线渠道将同一份 `transfer.key` 放到新机 `~/.mnemon-sync/` 下。Windows 中 `~` 表示当前用户的主目录。**新机不执行 keygen 或 init**，也不复制旧机的配置、镜像和同步状态。

```sh
python -I -B setup.py join https://gitee.com/OWNER/REPO.git USERNAME
python -I -B client.py preview
```

若新机已有独立 `shared` 库，接入会停止。先分别备份两边的库，确认数据来源并处理迁移。不要删除本机库来绕过检查。自动合并依赖共同基线。

接入成功后，在需要使用此库的设备上运行 `mnemon store set shared`，确认各 AI 客户端的 Mnemon 插件或工具也指向该库。用一条无敏感内容的测试记忆试一次往返同步，确认另一端能读到后再正式使用。

## 4. Windows 可选计划任务

先手动同步成功，再在当前用户登录会话下执行。

```powershell
python -I -B -X utf8 watch.py install
```

在桌面「Mnemon Sync」文件夹里，点「添加启动图标」，选择可信的本机应用或快捷方式，再选对应客户端。点击生成的图标会先同步，失败时可能询问是否离线启动。「查看状态」显示最近几条运行日志及远端状态。

计划任务约一分钟后首次启动，随后每 5 分钟检查一次，只在当前用户登录期间运行。睡眠时不会唤醒电脑。退出客户端后如需马上换机，仍建议点一次「推送」。

点击「停用自动同步」或执行 `python -I -B -X utf8 watch.py remove` 即可删除该任务，保留本地数据和手动按钮。
