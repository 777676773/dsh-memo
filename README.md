# 速记备忘录（dsh-memo）

银河麒麟 / UKUI 桌面的小窗口备忘录，参照滴答清单 / Microsoft To Do 的交互：快速输入、到期与提醒时间、置顶显示、完成后划线、托盘常驻与右键菜单。

![速记备忘录窗口示意](docs/preview.svg)

## 功能

- **快速输入**：窗口顶部输入框，回车即添加（一行一条）。
- **多条备忘录**：每条可单独设置「到期时间」和「提醒时间」（可分别设定，也可只设其一）。
- **到时提醒**：到点弹出右下角提醒卡片（置顶、不抢焦点），可「稍后提醒」5/15/60 分钟或直接完成，并播放提示音；系统托盘同时发通知。
- **快捷键呼出**：`Win+M`（Meta+M）显示/隐藏窗口；按 `Esc` 也可隐藏。
- **托盘常驻**：关闭/最小化只隐藏到系统托盘；托盘左键切换显示，右键菜单含 显示/隐藏、快速添加…、窗口置顶、开机自动启动、退出。
- **置顶显示**：列表中的置顶条目排在最前并带图钉标记；窗口也可整体置顶。
- **完成后划线**：点左侧圆圈完成，条目移入「已完成」并加删除线，可恢复。
- **周期重复**：新建/编辑备忘录时勾选「重复」，可选 每天 / 每周几 / 每月几号 并设定时间；到点自动生成一条待办（带周期标签并提醒），完成或删除后下个周期仍会按点继续生成。列表里的「周期任务」分组可编辑、暂停/启用、删除规则。
- **简洁界面**：无边框圆角卡片，右上角有置顶/最小化/关闭。

## 环境要求

- 银河麒麟 / UKUI 桌面，UKUI KWin（Wayland 会话 + XWayland）。
- 系统自带 `python3`、PyQt5（`QtWidgets`、`QtDBus`）、`gdbus`。
- DeepSeek Harness `^0.3.0-rc.2`。

## 安装

```bash
dsh plugin --profile web add github:777676773/dsh-memo
```

也可以在 DSH 插件管理器中添加本目录安装（`plugin_manager action: install_bundle target: <本目录绝对路径>`），或用 Release 附件：

```bash
dsh plugin --profile web add https://github.com/777676773/dsh-memo/releases/download/v1.0.4/dsh-memo-1.0.4.tgz
```

启用插件后，它会把运行时文件安装到 `~/.local/share/dsh-memo/`，写入开机自启动 `~/.config/autostart/dsh-memo.desktop` 和应用菜单项，并启动托盘常驻守护进程、通过 KWin 脚本注册 `Win+M` 快捷键。DSH 内可用 `/memo` 命令打开同一个窗口。

## 命令行

```bash
M=~/.local/share/dsh-memo/memod.py
python3 $M --show            # 显示窗口
python3 $M --hide            # 隐藏
python3 $M --toggle          # 切换
python3 $M --quick-add "内容" # 快速添加
python3 $M --status          # 状态 JSON
python3 $M --write-icon png  # 导出图标
```

命令行通过 D-Bus（`org.dsh.Memo`）转发到已运行的常驻实例。

## 数据与文件

| 路径 | 说明 |
| --- | --- |
| `~/.local/share/dsh-memo/memos.json` | 备忘录与设置（权限 0600，本地保存） |
| `~/.local/share/dsh-memo/daemon.log` | 运行日志 |
| `~/.local/share/dsh-memo/icon.png` | 托盘/菜单图标 |
| `~/.config/autostart/dsh-memo.desktop` | 开机自启 |
| `~/.local/share/applications/dsh-memo.desktop` | 应用菜单 |

插件不在本地记录之外发送任何备忘录内容，也不包含遥测。

## 卸载

先禁用/移除插件，再删除 `~/.local/share/dsh-memo/`、`~/.config/autostart/dsh-memo.desktop`、`~/.local/share/applications/dsh-memo.desktop`，并在 KWin 中卸载 `dshmemo` 脚本（`gdbus call --session --dest org.ukui.KWin --object-path /Scripting --method org.ukui.kwin.Scripting.unloadScript dshmemo`）。

## 已知限制

- 仅支持 UKUI KWin 桌面；其他桌面环境会跳过启动。
- 快捷键依赖当前图形会话；若 `Win+M` 未生效，可重新运行 `~/.local/share/dsh-memo/start.sh` 载入 KWin 脚本，或在系统快捷键设置中重新绑定 `Memo: Show / Hide`。
- 提醒与数据都在本机，不跨设备同步。

## 许可证

MIT
