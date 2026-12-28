# TeraLink Python 版

**0.3.0 alpha。** 公司电脑不让运行 `TeraLink.exe` 时用这个版本：双击 `TeraLink.bat` 打开窗口，功能和 exe 版一样（Tera Term 自动登录、RDP 一键连接），另外加了**任务 / 脚本**：本地打包 WAR、上传到 Linux 服务器指定目录、在服务器上执行命令，一键跑完。

只用 Python 标准库就能启动；上传和服务器命令推荐装 `paramiko`（见下文）。

> 仍是 alpha 版。Windows CI 覆盖真实 Tk 窗口、DPAPI 和 Tera Term 宏，Linux CI 使用真实 sshd。公司电脑的策略、首次指纹弹窗和 mstsc 登录仍需实机验证。第一次用请先拿测试服务器试。

## 需要什么

| 项目 | 说明 |
|---|---|
| Windows 10 / 11 | 密码用 Windows DPAPI 加密，只支持 Windows |
| Python 3.8 或更新 | 需要带 tkinter（官方安装包默认勾选「tcl/tk and IDLE」） |
| Tera Term 5.x | 只有「Tera Term · SSH」登录需要；目录里要同时有 `ttermpro.exe` 和 `ttpmacro.exe` |
| paramiko（可选） | 上传和服务器命令用。不装时自动改用 Windows 自带 OpenSSH，但那样只能用 SSH 密钥登录 |

### 电脑上没有 Python 怎么办

按顺序试：

1. 从 python.org 下载安装包，选 **Install for current user**（不需要管理员），勾选 *tcl/tk and IDLE*。
2. 如果安装包也被拦：在别的电脑上装好 Python，把整个 Python 文件夹（含 `pythonw.exe`、`tcl`、`Lib`）复制到本目录下，改名为 `python`，即 `.\python\pythonw.exe`。`TeraLink.bat` 会优先用它。
   注意：官方的 *embeddable zip* 不带 tkinter，不能用。
3. 公司已有 Anaconda / WinPython 等，也可以直接用，只要 `python -c "import tkinter"` 不报错。

## 开始使用

1. 把整个 `python` 文件夹复制到电脑上（不要只拷 bat）。
2. 双击 **`TeraLink.bat`**。打不开时双击 `TeraLink-debug.bat`，它会留着黑窗口显示错误。
3. 如果以前用过 exe 版，首次启动会询问是否导入旧连接。同一个 Windows 账户下密码可以直接沿用，不用重新输入。之后也可以在「连接」页点「导入旧版连接」。
4. 需要上传或服务器命令时，双击 **`install-deps.bat`** 安装 paramiko（只装到当前用户）。

### 公司网络装不了 paramiko

- 需要代理：在命令提示符里先执行 `set HTTPS_PROXY=http://代理地址:端口`，再运行 `install-deps.bat`。
- 完全离线：在一台能上网、**Python 版本相同**（例如都是 3.12 64 位）的电脑上运行 `download-wheels.bat`，把生成的 `wheels` 文件夹一起拷过来，再运行 `install-deps.bat`，它会自动离线安装。
- 都不行：任务仍可用 Windows 自带 OpenSSH（`ssh.exe` / `scp.exe`），前提是已经配置 SSH 密钥登录。窗口底部状态栏会显示当前用的是哪种 SSH 组件。

## 连接页

和 exe 版一样：

- **Tera Term · SSH**：填主机、端口（默认 22）、用户名、密码。双击或点「连接 →」，自动打开 Tera Term 并登录。首次连接请在 Tera Term 里核对主机指纹。
- **Windows 远程桌面 · RDP**：可以选你已有的 `.rdp` 文件（沿用网关、显示等设置，原文件不改），也可以手填地址。TeraLink 只向 mstsc 提供一组凭据。进入远程桌面后出现的 Windows 安全性、管理员提权或 MFA 提示仍需本人处理。
- 搜索支持名称、地址、用户名、分组；`Ctrl+N` 新增，`Ctrl+F` 搜索，列表里按回车连接。
- 勾选「连接后退出启动器」后，连接成功会自动关闭窗口；远程会话不受影响。
- **登录后执行**（仅 SSH）：每行一条命令，登录成功后在 Tera Term 里依次输入，例如 `sudo su -`、`cd /opt/tomcat/logs`。勾选「遇到 sudo 密码提示时自动输入登录密码」后，只有在终端出现 `Password` / `パスワード` / `密码` 提示时才输入密码；没出现就不发送。命令和密码都经本机管道交给宏，不写入任何文件。

## 任务 / 脚本页

一个任务由若干步骤组成，按顺序执行，任何一步失败就停止（单步可以设置“失败时继续”）。日志显示在窗口下方，同时写入日志文件。

| 步骤 | 做什么 |
|---|---|
| **本地命令/脚本** | 用 cmd 执行命令，例如 `mvn -q clean package -DskipTests`、`call build.bat`。多行依次执行，任一行失败就停止。可以点「选择脚本文件…」直接选 `.bat` / `.ps1` / `.py` |
| **生成 WAR** | 把 Web 根目录打成 `.war`，不需要 JDK 或 Maven。可排除 `*.bak, .git` 等文件。打包成功后才替换旧 WAR，取消或目录读取失败时保留旧文件 |
| **上传到服务器** | 通过 SFTP 把本地文件传到 Linux 服务器的指定目录，目录不存在会自动创建 |
| **服务器命令** | 在服务器上执行命令并显示输出，例如重启服务、查看日志。走的是非登录 shell，环境变量可能比 Tera Term 里少，需要时写成 `bash -lc '…'` |

上传和服务器命令使用「连接」页保存的 **SSH 连接**（账号密码），不需要另外配置。

### 日文日志编码

本地命令和服务器命令都会读取标准输出及错误输出。旧任务无需修改即可使用自动识别。

| 设置位置 | 默认值 | 适用场景 |
|---|---|---|
| 「本地命令/脚本」步骤的「日志编码」 | 自动识别 | 为某个批处理、Java 程序或构建命令指定输出编码 |
| 「连接 → 编辑」中 SSH 连接的「日志编码」 | 自动识别 | 为这台服务器的命令设置常用编码 |
| 「服务器命令」步骤的「日志编码」 | 跟随 SSH 连接 | 单独指定编码，或选「自动识别」覆盖连接设置。其他步骤仍沿用各自设置 |

已知日文 Windows 程序使用 Windows-31J 或 MS932 时，选 **CP932**，可显示 `髙①㈱` 等扩展字符。严格使用 JIS 字符映射的系统选 **Shift_JIS（SJIS）**。例如相同的 `81 60` 两个字节在 CP932 中显示为 `～`，在 Shift_JIS 中显示为 `〜`。另可选 UTF-8、EUC-JP 或「本机默认」（运行 TeraLink 的 Python 首选编码）。

自动模式按行尝试 UTF-8，再根据日文假名等特征判断 CP932 或 EUC-JP，本地命令还会尝试本机默认编码。自动模式把常见 SJIS 按 CP932 解码。每条命令中首次采用某种非 ASCII 文本编码时，会在日志中注明。很短的文本、同一行混用编码或多种编码都能解释的字节可能误判。无法解码的字节用 `\xNN` 标出。

设置仅影响任务输出的解码，不会修改远程文件、命令、密码、系统代码页或 Tera Term 的终端设置。TeraLink 自己的日志文件统一按 UTF-8 保存。修改编码后对新执行的命令生效。

### 变量

在步骤里可以写这些占位符，运行时会替换：

| 变量 | 含义 |
|---|---|
| `${ARTIFACT}` | 上一步生成的 WAR，或上一次上传的本地文件 |
| `${REMOTE_FILE}` | 上一次上传到服务器后的完整路径 |
| `${NOW}` | 时间戳，例如 `20261006-153000` |
| `${TODAY}` | 日期，例如 `20261006` |
| `${TASK}` | 任务名 |

只替换上面这几个。服务器命令里的 `$HOME`、`${JAVA_HOME}` 这类 shell 写法原样保留。

上传的“本地文件”支持通配符：`C:\work\myapp\target\*.war` 有多个匹配时取最新的一个。

### 模板

「从模板新建」提供：

- **Maven 打包并部署到 Tomcat**：`mvn package` → 用 sudo 把 `target\*.war` 放到 `/opt/tomcat/webapps/myapp.war`（所有者 tomcat:tomcat）→ 等 5 秒后用 sudo 看 `catalina.out`
- **目录打包 WAR 并上传**：直接把 `WebContent` 打成 WAR 再上传
- **运行本地脚本**
- **服务器命令（重启服务）**

模板里的路径都是示例，保存前改成你自己的。

### 用 sudo 部署到 /opt/tomcat/webapps

上传和服务器命令步骤都可以勾选 sudo，sudo 要密码时自动使用该连接保存的登录密码：

- **上传**勾选「用 sudo 放入」：先传到服务器 `/tmp/teralink-…`（仅本人可读），再用 sudo 复制到目标目录，可选设置所有者（如 `tomcat:tomcat`），权限 644，然后改名覆盖（覆盖前备份），最后删除临时目录。
- **服务器命令**勾选「用 sudo 执行」：整条命令以 root 运行（例如 `systemctl restart tomcat`）。
- 密码只在 sudo 真正提示时通过标准输入发送一次；密码错误时直接报错，不会重试。不写进命令行和日志。
- 需要 paramiko（Windows OpenSSH 后备方式不支持 sudo 步骤）。

### 上传的安全措施

- **临时文件**。每次上传使用独立的 `.teralink-随机串.part`，传完再改名。取消时尽量清理本次临时文件。网络中断后请检查目标目录。
- **覆盖前备份**（默认勾选）。备份名类似 `myapp.war.bak-20261006-153000-4dca82ef`，备份失败就停止。备份不会自动清理，请定期检查。
  - 普通 SFTP 先改名备份，再发布新文件，中间可能短暂缺少目标文件。发布失败时尝试恢复，无法恢复时日志会给出备份路径。关闭备份后，服务器必须支持原子替换才能覆盖已有文件。
  - sudo 和 OpenSSH 使用 Linux 的 `ln -T` 在同目录创建备份硬链接，再用 `mv -fT` 替换。目标文件系统或权限不允许硬链接时，备份会失败。
- **服务器指纹**。paramiko 首次连接会显示 SHA256 指纹，请先核对再保存。OpenSSH 后备模式使用 `accept-new`，会自动记录首次看到的指纹。两者都会拒绝已保存的指纹发生变化的连接。
- **运行前确认**（默认勾选）。在可滚动的确认窗口核对命令原文、目标账号和地址、sudo、上传路径和备份选项。变量会在执行对应步骤时替换。
- 服务器命令不能交互输入；除 sudo 的密码提示外，需要输入的命令请改成非交互写法。

### 分享任务给同事

「导出任务…」生成的 JSON 文件不含连接密码，但会保留命令、说明和路径原文。分享前请检查其中有没有敏感信息。

「导入任务…」只自动匹配本机唯一的同名 SSH 连接。名称缺失、重名或仅有同名 RDP 连接时，需要手动选择服务器才能保存。导入的任务默认重新勾选运行前确认。

## 数据保存在哪

| 路径 | 内容 |
|---|---|
| `%LOCALAPPDATA%\TeraLinkPy\data.json` | 连接和任务。密码用 Windows DPAPI 按当前用户加密 |
| `%LOCALAPPDATA%\TeraLinkPy\known_hosts` | 已确认的服务器指纹 |
| `%LOCALAPPDATA%\TeraLinkPy\logs\` | 每天一个执行日志；出错时还有 `crash-*.log` |
| `%LOCALAPPDATA%\TeraLinkPy\rdp\` | 启动 RDP 时生成的连接文件（密码已加密） |

exe 版的数据（`%LOCALAPPDATA%\TeraLink\`）不会被修改。两个版本可以共存。

**Microsoft Store 版 Python**：它会把写入 AppData 的文件重定向到私有目录，Tera Term 和远程桌面都读不到。检测到 Store 版时，数据目录自动改为 `%USERPROFILE%\TeraLinkPy`，并迁移之前保存的数据。执行日志第一行会显示实际的数据目录。也可以用环境变量 `TERALINK_DATA_DIR` 指定任意目录。

## 安全说明

- 密码不以明文落盘。换电脑或换 Windows 账户后需要重新输入密码。
- Tera Term 登录沿用 exe 版的做法：密码通过只允许当前 Windows 用户访问的命名管道传给本次启动的宏，并核对接收进程的 PID。密码不出现在命令行参数、宏文件、日志或剪贴板里。
- 日志只记录命令和输出，不记录密码。但服务器命令的输出会原样写进日志，不要在命令里直接写密码。
- 同时只能打开一个 TeraLink 窗口，避免两个窗口互相覆盖数据。

## 常见问题

| 现象 | 处理 |
|---|---|
| 双击 bat 闪一下就没了 | 运行 `TeraLink-debug.bat` 看错误 |
| 提示没有 tkinter | 重新运行 Python 安装包，选 Modify，勾选 *tcl/tk and IDLE* |
| `python` 打开了 Microsoft Store | 那是系统的占位快捷方式，不是真的 Python。按上文安装 Python |
| 上传时“登录失败” | 确认服务器允许密码登录（`PasswordAuthentication yes`），并检查连接页保存的密码 |
| 指纹不一致被拦截 | 先向管理员确认服务器是否重装过；确认无误后，从 `known_hosts` 删除那一行再试 |
| 本地或 SSH 输出乱码 | 检查「日志解码（自动）」记录，在对应步骤手动选择源程序实际输出的编码。若仅在编辑器里乱码，用 UTF-8 打开 TeraLink 日志文件 |
| 装了 paramiko 仍提示用 OpenSSH | 公司可能拦截了 Python 的扩展库（`.pyd`）。运行 `TeraLink-debug.bat`，再执行 `python -c "import paramiko"` 看报错 |

## 开发

```bat
cd python
python -m unittest discover -s tests
```

基础测试不需要 Windows、Tera Term、paramiko 或 tkinter。Windows 上会额外运行真实 Tk 窗口测试。在有图形桌面和 tkinter 的 macOS 或 Linux 上，可在 `python` 目录运行 `TERALINK_TEST_TK=1 python3 -m unittest discover -s tests` 检查真实窗口、滚动和长任务按钮。真实 SSH 测试需要专用的 Linux 测试环境，配置见 `tests/test_integration_ssh.py`。

代码结构：

| 文件 | 作用 |
|---|---|
| `teralink/model.py` | 数据结构、校验、数据文件读写、旧版导入 |
| `teralink/vault.py` | DPAPI 加密（ctypes） |
| `teralink/teraterm.py` · `winpipe.py` | Tera Term 宏和安全命名管道 |
| `teralink/rdp.py` | RDP 连接文件 |
| `teralink/remote.py` | SSH / SFTP（paramiko，或 Windows OpenSSH） |
| `teralink/logcodec.py` | 本地与 SSH 任务共用的日志编码识别、手动解码和异常字节提示 |
| `teralink/tasks.py` | 任务执行、WAR 打包、模板 |
| `teralink/ui.py` | tkinter 界面 |
