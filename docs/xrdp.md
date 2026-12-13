# NixOS on WSL2：xrdp + XFCE 远程桌面

> 环境：Windows 11 / WSL 2.5.9.0 / NixOS-WSL 2611.7.3（NixOS 26.11）/ xrdp 0.10.6.1 / xorgxrdp 0.10.5 / xfce4-session 4.20.4 / xfce4-panel 4.20.8
> 记录日期：2026-12-12

WSLg 只能把 Linux 图形程序当单窗口（RAIL）投到 Windows，没有面板、没有桌面、也拖不动。想要一个完整的桌面就得在 WSL 里跑 xrdp，Windows 侧用 mstsc 连。

---

## 一、连接方式

WSL 里的 IP 每次重启都可能变，先查：

```powershell
C:\Windows\System32\wsl.exe -d NixOS -e bash -lc "hostname -I"
```

端口是 **3390**，不是 3389（`xrdp.ini` 里的 `port=3389` 被启动参数 `--port 3390` 覆盖，日志里能看到 `--port parameter found, ini override [3390]`）。3389 留给 Windows 自己的远程桌面。

```powershell
mstsc /v:172.27.213.36:3390
```

已知地址行为：

| 地址 | 结果 | 原因 |
| --- | --- | --- |
| `172.27.213.36:3390` | 通 | WSL 自己监听的地址 |
| `localhost:3390` | 通 | 走 wslrelay 的 `::1:3390`（IPv6 回环） |
| `127.0.0.1:3390` | 不通 | wslrelay 只绑了 IPv6 回环，没绑 127.0.0.1 |
| `localhost:3389` | 0x204 | 这是 Host 自己的 RDP，不是 WSL |

登录凭据：用户 `nixos`，密码见 README 速查表（示例统一写作 `root`）。

---

## 二、0x204 不是网络问题，是「连了自己」

mstsc 报：

```text
由于以下原因之一，无法连接到远程计算机：
1) 未启用对服务器的远程访问
2) 远程计算机已关闭
3) 远程计算机在网络上不可用
错误代码 0x204，扩展 0x0
```

第一反应都是防火墙/端口，实际是 `localhost:3389` 连到了 **宿主机自己**。本机 `fDenyTSConnections=0`、3389 双栈监听都正常，所以握手能成；但 `fSingleSessionPerUser=1`，同一账号用 RDP 登自己的 console 会话，建立瞬间就被踢掉，客户端拿到的就是 0x204。

判定证据（不用猜，日志里有）：

```powershell
Get-WinEvent -LogName 'Microsoft-Windows-TerminalServices-RDPClient/Operational' -MaxEvents 20 |
  Select-Object TimeCreated, Id, Message
```

典型序列：23:46:19 目标 `localhost` 开始连接 → 23:46:35 以 `0x80004004`（TCP 超时）断开；而几分钟前同一个客户端连别的目标还是正常的。

```powershell
qwinsta
```

看 `console` 会话是不是 Active，`fSingleSessionPerUser` 是不是 1：

```powershell
Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server' -Name fSingleSessionPerUser, fDenyTSConnections
```

结论：**要连的是 WSL 的 IP:3390，不是 localhost:3389**。

---

## 三、WSL 会自动关机，把会话一起带走

现象：mstsc 每次连上都弹「你的远程桌面服务会话已结束」，或者直接「无法连接到远程计算机」；`wsl -l -v` 显示 `Stopped`；xrdp 日志里反复出现：

```text
xrdp-pre-start: Generating 2048 bit rsa key...
xrdp-pre-start: saving to /run/xrdp/rsakeys.ini
```

每出现一次就代表 xrdp.service 重新启动了一次 —— WSL VM 被关掉又冷启动，systemd 从头拉起 xrdp，任何正在进行的 RDP 连接都会断。

`~/.wslconfig` 里加这个**不可靠**：

```ini
[wsl2]
vmIdleTimeout=86400000
```

真正有效的是在 Windows 侧挂一个常驻的 `wsl.exe` 客户端进程，只要它活着，VM 就不会空闲关闭：

```powershell
Start-Process -FilePath "C:\Windows\System32\wsl.exe" `
  -ArgumentList '-d','NixOS','--','exec','sleep','infinity' `
  -WindowStyle Hidden
```

验证：

```powershell
C:\Windows\System32\wsl.exe -l -v
```

间隔半分钟连查两次都是 `Running` 才算钉住。

注意：在 WSL 内部用 `setsid nohup sleep infinity &` 启动**不管用**。`wsl.exe` 一退出，那个进程跟着没了，VM 照样关。必须让 Windows 侧进程挂着。

### 开机自启（登录触发）

**必须做在 Windows 侧**。WSL 里的 systemd timer 在这里没有任何意义 —— 它要跑起来的前提就是 WSL 已经被拉起来了，而"被拉起来"正是要解决的问题，鸡生蛋。

脚本 `C:\Users\YING2\bin\wsl-keepalive.ps1`：

```powershell
Start-Process -FilePath "C:\Windows\System32\wsl.exe" `
    -ArgumentList '-d','NixOS','--','exec','sleep','infinity' `
    -WindowStyle Hidden
```

注册计划任务（普通权限即可，不需要管理员）：

```powershell
$action = New-ScheduledTaskAction -Execute "C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe" `
  -Argument '-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "C:\Users\YING2\bin\wsl-keepalive.ps1"'
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName "WSL-NixOS-Keepalive" -Action $action -Trigger $trigger -Settings $settings -Force
```

验证：手动跑一次 `Start-ScheduledTask -TaskName "WSL-NixOS-Keepalive"`，任务本身几秒就结束（`LastTaskResult = 0`），但它拉起的 `wsl.exe` 会留在后台，`wsl -l -v` 保持 `Running`。

**走过的弯路**：

- 用 `wscript.exe` 包一个 VBS（`sh.Run cmd, 0, False`）看起来最干净、完全不闪窗，但实测**拉不起保活**：日志有执行记录，`Get-Process wsl` 数量不变，Linux 侧也没有新的 `sleep infinity`。同样一条命令换成 PowerShell 的 `Start-Process -WindowStyle Hidden` 立刻就生效。走 VBS 这条路会白折腾半天。
- 别去"清理重复的保活进程"。`wsl.exe` 之间共享同一个 VM 会话，`Stop-Process` 掉几个之后剩下的也会跟着退出，VM 立刻 `Stopped`（实测把 8 个清到 1 个，结果是全没了）。重复的留着无害。
- `schtasks /create /sc onlogon` 也可以，但 `/tr` 里嵌套引号很难写对，用 `Register-ScheduledTask` 省事。

---

## 四、登录页自动化输入（脚本连的时候才需要）

xrdp 的登录框是 GTK 绘制的，`SendKeys` 发太快会吞字符（连 `nixos123` 都能变成 6 个星号）。稳妥顺序：

1. `AppActivate` 激活 mstsc 窗口
2. 鼠标点一下 username 输入框（**必须先点**，否则键盘事件进不去）
3. 逐字符发送，每字符间隔 150 ms
4. 点 password 框，重复
5. 点 OK

有个坑：如果附着「你的远程桌面服务会话已结束」的模态框，点哪里都没反应，必须先按 Enter 关掉它 —— 但那个对话框关掉后 mstsc 常常直接退出。所以**先解决第三节的保活**，让这个框根本不出现。

---

## 五、桌面起来了但黑屏、没图标、窗口拖不动

三个症状，两个根因。

### 1. 没有窗口管理器（窗口拖不动、没标题栏）

```bash
xprop -root _NET_SUPPORTING_WM_CHECK
```

没有 atom（或报 `no such atom`）就说明 `xfwm4` 根本没跑。此时窗口是「无边框浮贴」状态，自然拖不动。

手动拉起并写自启兜底：

```bash
nohup xfwm4 --replace >/dev/null 2>&1 &
```

`~/.config/autostart/xfwm4.desktop`：

```ini
[Desktop Entry]
Type=Application
Name=xfwm4
Exec=xfwm4 --replace
OnlyShowIn=XFCE;
X-GNOME-Autostart-Phase=WindowManager
```

起来后 `_NET_SUPPORTING_WM_CHECK` 会变成一个窗口 id，窗口有了标题栏和最小化/最大化/关闭。

### 2. xfdesktop 认为自己在 Wayland（黑壁纸、没图标）

```bash
xfdesktop
```

```text
** (xfdesktop): WARNING **: It appears your Wayland compositor does not support the Layer Shell protocol
** (xfdesktop): CRITICAL **: Your compositor must support the zwlr_layer_shell_v1 protocol
```

根因是 WSLg 注入了 `WAYLAND_DISPLAY=wayland-0`，GTK 一看到它就选 Wayland 后端，然后找不到 layer-shell 协议直接退出。

`~/.config/environment.d/*.conf` 里写 `GDK_BACKEND=x11` **没用** —— xrdp 的会话脚本只 source `/etc/profile` 然后直接 exec `xfce4-session`，不走 systemd user 的 environment.d。

正确的启动方式是把变量清掉再强制 X11：

```bash
env -u WAYLAND_DISPLAY GDK_BACKEND=x11 XDG_SESSION_TYPE=x11 xfdesktop
```

`~/.config/autostart/xfdesktop.desktop` 对应写成：

```ini
[Desktop Entry]
Type=Application
Name=Xfdesktop
Exec=sh -c "unset WAYLAND_DISPLAY; export GDK_BACKEND=x11 XDG_SESSION_TYPE=x11; exec xfdesktop"
OnlyShowIn=XFCE;
X-GNOME-Autostart-Phase=Desktop
```

`xfce4-notifyd` 是同一个根因，会弹「Unable to start notification daemon / wlr-layer-shell」。它只是通知功能不可用，点掉（`application-exit`）不影响桌面；想彻底压掉就给它也套同样一层 `sh -c` 包装。

> 2026-12-12 补：上面这些都是补丁。真正一次解决的办法是在 xrdp 会话入口就把 `WAYLAND_DISPLAY` 清掉，见第九节。

---

## 六、面板（panel-1 / dock）位置

`xfce4-panel` 的 position 是一个字符串：`p=<锚点>;x=<偏移>;y=<偏移>`，`p` 的枚举值不直观，只能实测。1920×1080 下的结果：

| p | 实际落点 |
| --- | --- |
| 1 | 顶部（个别时候落屏幕底部，取决于上一次拖动记录） |
| 2 | 右上角 |
| 3 | 右侧中部 |
| 4 | 左上角 |
| 5 | 屏幕正中浮空 |
| 6 | 顶部、`length=100` 时横跨全宽（panel-1 用的就是这个） |
| 10 | 屏幕最左边缘，配合 `autohide-behavior=1` 自动隐藏（panel-2 原始配置） |

改完必须重启面板才生效：

```bash
xfce4-panel -r
```

**别用 `pkill -f xfce4-panel`**：你自己那条 `bash -lc "...xfce4-panel..."` 的命令行里也带着这个字符串，会被一起干掉（现象是命令返回 15/SIGTERM，面板消失）。用精确匹配：

```bash
pkill -x xfce4-panel
```

面板被拖到屏幕外、或者重启后不出来时：

```bash
pkill -x xfce4-panel; sleep 2; setsid nohup xfce4-panel >/tmp/panel.log 2>&1 &
```

配置存在 `~/.config/xfce4/xfconf/xfce-perchannel-xml/xfce4-panel.xml`，直接改文件也行，但 `xfconfd` 活着的时候会被内存值覆盖回去，改文件要在没有面板会话时改，或者直接用 `xfconf-query`：

```bash
xfconf-query -c xfce4-panel -p /panels/panel-2/position -s "p=10;x=0;y=0"
xfconf-query -c xfce4-panel -p /panels/panel-2/autohide-behavior -s 1
```

dock（panel-2）的默认形态就是**贴在屏幕最左边缘、自动隐藏**，鼠标贴边才滑出来 —— 不是没有，是看不见。想要常显就把 `autohide-behavior` 改成 0。

---

## 七、排查清单

```bash
# WSL 是否还活着（Windows 侧）
C:\Windows\System32\wsl.exe -l -v

# xrdp 两个服务
systemctl status xrdp xrdp-sesman --no-pager
ss -lntp | grep 3390

# 会话里的关键进程
pgrep -a "xfce4-session|xfwm4|xfdesktop|xfce4-panel"

# 窗口管理器是否接管
xprop -root _NET_SUPPORTING_WM_CHECK

# 分辨率（面板位置全按这个算）
xrandr | head -3
```

会话起不来时的完整重置：

```bash
pkill -x xfce4-panel
pkill -x xfdesktop
pkill -x xfwm4
pkill -f xfce4-session
pkill -f "Xorg :10"
pkill -f xrdp-sesexec
```

然后 Windows 侧关掉 mstsc 重新连。

---

## 八、路径速查

| 项 | 路径 / 值 |
| --- | --- |
| xrdp 配置 | `/nix/store/...-xrdp.conf/xrdp.ini`（只读，store 路径） |
| sesman 配置 | 同目录 `sesman.ini`，`DefaultWindowManager` 指向 `startwm.sh` |
| 会话启动脚本 | `startwm.sh`：source `/etc/profile` → exec `xfce4-session` |
| 面板配置 | `~/.config/xfce4/xfconf/xfce-perchannel-xml/xfce4-panel.xml` |
| 自启项目录 | `~/.config/autostart/` |
| 会话显示号 | `:10` 起（`X11DisplayOffset=10`，被占用会递增到 :11、:12，用 `ls /tmp/.X11-unix/` 确认） |
| xrdp 端口 | 3390 |
| 用户 | `nixos`（sudo 免密） |

> `sudo -n passwd nixos` 可以直接改密码，不用输旧密码；`passwd -S nixos` 看状态，第二列是 `P` 表示已设置。

---

## 九、点 File Manager 冒出 Windows 任务栏（RAIL 窗口）

现象：在 mstsc 里点文件管理器或桌面图标，屏幕上多出一个带 Windows 标题栏、标题写着 `nixos - Thunar (NixOS)` 的窗口，Windows 任务栏上同时出现一个 Thunar 图标。

Windows 侧枚举可见窗口，一眼就能确认：

```powershell
# 用 EnumWindows 列出 <pid> | <class> | <title>
[EW2]::List() | Where-Object { $_ -match 'RAIL' }
# 35496 | RAIL_WINDOW | [WARN:COPY MODE] nixos - Thunar (NixOS)
```

`RAIL_WINDOW` 说明这个窗口不是 mstsc 画面的一部分，而是 WSLg 的 RAIL 投递窗口 —— Linux 程序被当成 Windows 原生窗口贴到桌面上，所以 Windows 任务栏会多一个 Thunar。

根因还是 `WAYLAND_DISPLAY`：会话环境里带着 WSLg 的 `wayland-0`，GTK 程序启动时优先选 Wayland 后端，于是连到 WSLg 的 compositor，窗口经 RAIL 输出到 Windows。之前面板/dock 时有时无、xfdesktop 黑屏，也是同一个原因（程序跑了 Wayland 后端，窗口根本不在 xrdp 的 X 屏幕上）。

**一次解决的办法**：把 xrdp 的 window manager 从裸 `xfce4-session` 换成一个先洗环境的脚本，改 `/etc/nixos/configuration.nix`：

```nix
services.xrdp = {
  enable = true;
  port = 3390;
  defaultWindowManager = "${pkgs.writeScript "xrdp-startwm" ''
    #!${pkgs.runtimeShell}
    if [ -f /etc/profile ]; then . /etc/profile; fi
    unset WAYLAND_DISPLAY
    unset WAYLAND_SOCKET
    export GDK_BACKEND=x11
    export QT_QPA_PLATFORM=xcb
    export XDG_SESSION_TYPE=x11
    export XDG_CURRENT_DESKTOP=XFCE
    exec ${pkgs.xfce.xfce4-session}/bin/xfce4-session
  ''}";
  openFirewall = false;
};
```

```bash
sudo nixos-rebuild switch
sudo systemctl restart xrdp-sesman
sudo systemctl restart xrdp
```

之后 `cat /etc/xrdp/startwm.sh` 应指向 `/nix/store/...-xrdp-startwm`。

验证三点：

1. 新会话里 `pgrep -a xfce4-panel` 有进程，桌面有壁纸和图标，没有 `wlr-layer-shell` 弹窗；
2. Windows 侧枚举窗口查不到 `RAIL_WINDOW`；
3. 点 File Manager，Thunar 出现在 mstsc 画面里，Windows 任务栏不变。

踩过的坑：

- 只 `restart xrdp` 不动 `xrdp-sesman`，旧 sesman 会继续用旧启动脚本，新会话照样是脏的。
- 清会话要连 Xorg 一起杀（`sudo kill -9 <Xorg :10 的 pid>`），否则显示号被占着，下一个会话跳到 `:11`、`:12`，所有写死 `DISPLAY=:10` 的手工命令全报 `cannot open display`。
- 旧会话残留的孤儿进程（`ppid=1`）会一直挂着 RAIL 窗口，用 `sudo kill -9 <pid>` 清掉。

---

## 十、登录页免输账号密码（预填凭据）

### 现象

每次 mstsc 连上，xrdp 都弹一个 `Login to nixos` 窗口，要求填 Username 和 Password，只有自己一台机器、一个用户，很烦。

### 做法：登录页里把账号密码预填好

xrdp 的登录页字段由 `/etc/xrdp/xrdp.ini` 里 `[Xorg]` 段的 `username=` / `password=` 决定，默认都是 `ask`。NixOS 的 `services.xrdp` 模块没暴露单独选项，但留了 `extraConfDirCommands`，可以在生成配置目录之后插一条 sed：

```nix
  services.xrdp = {
    enable = true;
    port = 3390;
    defaultWindowManager = "...";
    openFirewall = false;
    # RDP 登录页预填账号密码，连上直接回车就进桌面
    extraConfDirCommands = ''
      sed -i 's/^username=ask/username=nixos/' $out/xrdp.ini
      sed -i 's/^password=ask/password=root/' $out/xrdp.ini
    '';
  };
```

```bash
sudo nixos-rebuild switch
sudo systemctl restart xrdp-sesman
sudo systemctl restart xrdp
```

验证：

```bash
grep -n -A6 "^\[Xorg\]" /etc/xrdp/xrdp.ini
# username=nixos
# password=root
```

### 效果

重新连 mstsc，登录页只剩一个 `Session: Xorg` 下拉框和 OK / Cancel 两个按钮，**Username、Password 输入框直接消失了**，点 OK 就进桌面。实测点了 OK 之后 xfce4-session 和新的 Xorg 正常起来（`pgrep -a xfce4-session`、`ls /tmp/.X*-lock` 都能对上）。

想少点一下鼠标，就在登录页按 Tab 把焦点挪到 OK 再回车；注意焦点默认在 Session 下拉框上，直接按回车会把下拉框展开，不是提交。

### 想彻底零点击（试过，没成，已回滚）

两条路都试了：

1. **`autorun=Xorg`**：`[Globals]` 里有这个键，注释写着"客户端发送了用户名密码时自动登录"。但新版 mstsc 用的 `msrdc` 客户端默认不把凭据塞进 RDP 层，所以登录页照旧弹出来，没起作用。
2. **`cmdkey` 预存凭据 + `autorun`**：`cmdkey /generic:TERMSRV/172.27.213.36:3390 /user:nixos /pass:root` 之后重连，sesman 日志里能看到 PAM 认证通过，但客户端窗口起不来、桌面不显示，行为不稳定。

结论：`autorun` 这行已从配置里删掉，`cmdkey` 存的两个凭据也删了，只保留 username/password 预填。**省事目标是"不用打字"，不是"不用点击"，点到 OK 就够。**

### 注意

密码是**明文**写在 `/etc/xrdp/xrdp.ini` 里的，而 `/etc` 下的文件是 world-readable，同机其他用户 `cat` 就能看到。这台是单人 WSL、只监听本机，可以接受；如果是多人服务器或者暴露在外网，别用这招。

### 连上蓝屏然后闪退（孤儿会话 + 残留锁）

改完配置、重启过 `xrdp-sesman` 之后，出现过一次"mstsc 点确定后蓝屏、等一会儿直接闪退"。

原因：重启 sesman 时旧的 `Xorg :10` 和 `xfce4-session` 还活着，sesman 已经不认得它们了（成了孤儿进程），`/tmp/.X10-lock` 也没释放。新连接要开 `:10` 被占住，客户端刚连上就被踢。

三步修：

```bash
pgrep -a Xorg
pgrep -a xfce4-session
sudo kill -9 <上面的 pid>
sudo rm -f /tmp/.X10-lock /tmp/.X11-lock /tmp/.X12-lock
sudo systemctl restart xrdp-sesman
sudo systemctl restart xrdp
```

修完实测直接连进桌面，连登录页都没出现。

**坑**：别图省事写 `pkill -9 -f "xfce4-"`，执行这条命令的 shell 命令行里本身就带这个字符串，会把自己一起杀掉，返回码 9，后面的清理和重启全不执行。要么 `kill -9 <pid>` 精确杀，要么 `pkill -9 -x 进程名`（按进程名精确匹配）。

---

## 十一、Windows 桌面上的 .rdp 快捷方式

桌面上那个 `NixOS-XFCE.rdp` 双击就能连，它本身不是程序，**就是个纯文本文件**，内容是一串 ini 风格的键值对。

### 当前内容

```ini
full address:s:localhost:3390
username:s:nixos
authentication level:i:0
enablecredsspsupport:i:1
screen mode id:i:2
desktopwidth:i:1600
desktopheight:i:900
session bpp:i:32
compression:i:1
redirectclipboard:i:1
smart sizing:i:1
```

### 两种创建方式

**手写**：记事本里新建，粘贴上面内容，另存为时文件名带 `.rdp`（保存类型选"所有文件"，编码 UTF-8），放桌面即可。

**图形界面导出**：`mstsc` 打开 → 点"显示选项"→ 填地址 `localhost:3390`、用户名 `nixos` → 点"另存为"，导出成 .rdp。

### 每行的意思

| 键 | 值 | 说明 |
| --- | --- | --- |
| `full address` | `localhost:3390` | 连接地址。**必须用 `localhost` 不能用 `127.0.0.1`**，wslrelay 只绑了 `::1`，走 IPv4 回环连不上 |
| `username` | `nixos` | 预填用户名，配合第十节的 xrdp.ini 预填密码，登录页直接点 OK |
| `authentication level` | `0` | 不校验服务器证书（xrdp 是自签名证书），本地用无所谓 |
| `enablecredsspsupport` | `1` | 启用 CredSSP/NLA 协商 |
| `screen mode id` | `2` | 窗口模式；改 `1` 是全屏 |
| `desktopwidth` / `desktopheight` | `1600` / `900` | 远端分辨率，想改就改这两行 |
| `session bpp` | `32` | 32 位色 |
| `compression` | `1` | 开压缩 |
| `redirectclipboard` | `1` | Windows ↔ 远端剪贴板互通 |
| `smart sizing` | `1` | 拖动窗口大小时画面跟着缩放，不是黑边 |

### 坑

1. **地址别改成 IP**：写成 `172.27.213.36:3390` 也能连，但 WSL 每次重启 IP 会变，用 `localhost` + wslrelay 转发才稳定。前提是 WSL 在跑、xrdp 在听 3390。
2. **分辨率改完要重连**才生效，改的是远端虚拟桌面尺寸，不是窗口大小。
3. **文件编码**：用记事本存成 UTF-8 没问题，别存成 UTF-16，mstsc 会读不进去。
4. 想加"记住凭据"，可以在图形界面里勾选后另存，.rdp 里会多一行 `password 51:b:<加密串>`，那串密码绑定当前 Windows 账户，换机器就失效。