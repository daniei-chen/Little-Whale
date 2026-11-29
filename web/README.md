# 小鲸鱼网页版

独立于 Flutter 手机端的 Python/FastAPI 服务。首期处理抖音、小红书的公开单条视频与图集：粘贴完整分享文案、解析、预览、逐项下载、勾选多张图片下载。

## 网页界面

独立 HTML 入口位于 `web/app/static/index.html`，由 FastAPI 在根路径 `/` 提供；CSS、JavaScript 与图标均随应用提供，不依赖外部字体、CDN 或前端构建服务。沿用手机版蓝色的轻量工作台：桌面左侧粘贴链接、右侧预览与下载，手机按输入、结果顺序排列，使用说明按需展开。

- 分享文案自动识别平台、剪贴板粘贴、清空输入、Ctrl / Command + Enter 快捷解析。
- 显示实际等待时长，可取消等待；异常响应和网络失败给出可读提示。
- 原生视频播放器；图集勾选、全选、图片放大、左右翻页、逐张或多文件下载；未解析时展示明确的结果空状态。
- 结果有效期提示与重新解析入口；页面不保存浏览记录、分享链接或用户 Cookie。

## Docker 部署

在仓库根目录执行：

```bash
cp .env.example .env
# 编辑 .env，设置 ACCESS_PASSWORD；登录用户名固定为 whale
docker compose up -d --build
curl http://127.0.0.1:8000/healthz
```

默认绑定宿主机 `127.0.0.1:8000`，适合由同一台机器的 Nginx/Caddy 提供 HTTPS。将 [`deploy/nginx.conf.example`](../deploy/nginx.conf.example) 的 `location` 配置放入你已有的 HTTPS 站点。Nginx 如果也运行在容器中，需要改用容器网络内的服务地址。

仅在可信网络直接访问时，可在 `.env` 中设置 `BIND_ADDRESS=0.0.0.0`，之后访问 `http://服务器IP:8000`。对公网使用时应设置访问密码并启用 HTTPS。不要将源链接、下载路径记录到额外的反向代理或 CDN 日志中。

配置项：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `ACCESS_PASSWORD` | 空 | HTTP Basic 访问密码；用户名为 `whale`。密码保护网页、解析接口和媒体接口；健康检查公开。 |
| `BIND_ADDRESS` | `127.0.0.1` | Docker 发布端口的宿主机监听地址。 |
| `PORT` | `8000` | 宿主机端口。 |
| `BROWSER_ENABLED` | `true` | 允许 Chromium 备用解析；设为 `false` 后仅使用 HTTP 解析。 |
| `PIP_INDEX_URL` | `https://pypi.org/simple` | 可选的可信 Python 包镜像源，仅影响构建下载；依赖版本仍按锁文件固定。 |

Compose 限制单容器约 1.5 GiB 内存，浏览器并发 1、解析并发 2、媒体连接并发 8。建议服务器至少有 2 GiB 可用内存，实际占用需要结合平台页面测量。镜像含 Chromium，首次构建会下载浏览器及系统依赖，需能访问 PyPI、Debian 软件源和 Playwright 下载源。

**只运行一个 Uvicorn worker。** 解析凭证存储在进程内，多 worker 会导致预览和下载偶发找不到凭证。多实例需要粘性路由或重新设计元数据存储，目前不包含该能力。

更新代码后执行 `docker compose up -d --build`。重启会清除所有解析结果，网页重新解析即可。

## “媒体不保存到服务器”的边界

- 应用没有媒体下载目录、数据库、对象存储或媒体缓存。不会先生成完整文件再提供下载。
- 图片与视频均按需从平台读取并转发；只暂存传输块，默认每块最多 64 KiB。开始传输前读取首块判断真实格式，拒绝伪装成媒体的登录/拦截 HTML。完整媒体不会缓存在进程中。
- 解析时需要短暂读取 HTML/JSON 页面数据（最多 4 MiB）；媒体地址、标题等元数据仅放在有容量上限的内存表中，最长 15 分钟，定时清理。重启即消失。不建立解析历史。
- Chromium 使用临时 profile。**提供的 Compose 配置**将根文件系统设为只读，`/tmp` 放入 tmpfs，无持久化卷，浏览器临时文件不写宿主机磁盘；禁止浏览器下载媒体、阻止媒体和图片加载。容器关闭后临时状态消失。
- Compose 的 Docker 日志驱动为 `none`；Uvicorn 不记录访问路径；应用不主动记录分享链接、媒体地址、Cookie 或页面正文。代理配置关闭缓冲、缓存、临时文件与该路径的访问日志。
- 媒体会经过服务器网络，占用出口带宽。当前版本统一使用同源流式代理来稳定处理 Referer、防盗链、预览与文件名，不承诺省中转带宽。
- tmpfs/内存仍受**宿主机**交换分区、休眠和故障转储策略影响。如果要求物理磁盘上绝无任何内存副本，还需在宿主机控制 swap/休眠/转储；仅靠应用无法保证。
- 本地开发直接运行 Python 时，Chromium 的临时目录使用操作系统普通临时目录；严格的不落盘运行以所提供的 Docker/tmpfs 配置为准。

## 解析机制和范围

1. 从分享文案提取平台链接，严格识别主机名，保留原始分享参数，逐次验证短链跳转。
2. 抖音优先尝试详情接口、手机分享页和作品页中的 `_ROUTER_DATA` / RSC `__pace_f`；按作品 ID 精确选择，避免提取推荐流中的其他作品。
3. 小红书解析 `__INITIAL_STATE__`，兼容移动端 `noteData.data` 和旧版 `noteDetailMap`；保留 `xsec_token`、`share_id` 等参数。
4. HTTP 方式失败后，使用独立、非持久化的 Chromium 会话读取页面数据和作品接口响应。默认不提供账号登录、Cookie 上传或自动验证码处理。
5. 原图、原视频资源优先，可用 CDN 候选依次尝试。选定后，同一个临时凭证固定使用同一资源，避免拖动进度条时切换编码导致字节偏移错误。媒体代理支持 GET、HEAD、单段 Range / 206 和客户端断开后的连接关闭；根据文件头决定下载扩展名。

“无水印”指优先选取平台提供的原始资源，不是修复/擦除原视频中的水印。原图节点失效时，小红书图片可能回退到分享图；部分视频只有平台播放流。页面会提示这些边界，不保证每条资源无水印。HEVC 视频可能无法在部分设备的浏览器中预览，可下载后使用本地播放器。

本期不包括：主页/合集批量采集、直播、私密/付费/DRM 内容、GIF/动态照片转换、服务端转码、服务端 ZIP 打包、断点任务持久化。图集可单张下载或顺序发起多文件下载；浏览器可能要求允许多个下载，手机系统的保存位置由浏览器决定。

## 网络边界

解析和媒体请求仅允许所需的平台与 CDN 域名，每次跳转重新校验。HTTP 传输层拒绝非公网地址，并连接到校验过的具体 IP，保留原域名的 TLS SNI 与证书校验，防止再次解析带来的 DNS 重绑定。浏览器资源也经过域名和公网 DNS 检查，禁用 service worker，不访问任意用户提交的域名。

媒体接口只接受解析成功时签发的随机临时凭证，不接受任意 URL 转发参数。解析接口有输入大小、请求频率、并发和总超时限制。默认不读取系统 HTTP 代理环境变量。

若服务器使用 VPN 的 Fake-IP DNS（把公网域名解析成 `198.18.0.0/15` 等非公网地址），请求会被拒绝。应让该服务使用能返回真实公网地址的 DNS/网络路径，**不要删除地址校验来绕过问题**。机房出口、地区、平台风控和分享链接有效期也会影响可用性；移动 App 可访问不代表机房 IP 一定可访问。

## 本地开发与测试

```bash
cd web
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
python -m playwright install --only-shell chromium
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log --no-proxy-headers
```

另开终端执行：

```bash
cd web
python -m pytest -q
node --check app/static/app.js
```

测试覆盖仓库真实抖音视频/图集 RSC 样本、小红书两代数据结构、分享参数保留、推荐内容隔离、模拟上游的 API→预览→下载链路、Range/HEAD、连接关闭、临时凭证过期、访问鉴权、DNS/跳转限制。测试所使用的模拟媒体不证明当前真实平台成功率。

### 最新验收记录（2026-11-30）

- 新版前端改为双栏工作台，移除大幅装饰区；提供结果空状态、折叠帮助，以及手机端单栏布局。浏览器检查覆盖 320、390、768、1024、1280、1440px 六种宽度：没有横向溢出，开始解析按钮在对应测试首屏内可见。
- 本地与 Linux Docker 内的 Python 测试均为 48 项通过；新版浏览器完整链路测试通过，包括图集选择、放大切换、PNG/MP4 实际下载、视频元数据、取消和错误恢复，无 JavaScript 异常。媒体使用受控上游的人工样本。
- 已完成 `python:3.12-slim-bookworm` 的 amd64 镜像构建，并执行完整 `deploy/test-docker.sh`。生产容器健康检查、HTML/CSS/JS、Chromium 启动、非 root 用户、只读根文件系统、`/tmp` tmpfs 与无对外发布端口检查通过；与同配置空闲容器比较，没有应用新增的可写层变化。
- 修复构建缺少 `libatomic.so.1`、Windows 导出 Linux 脚本时的 CRLF 换行，以及 Docker 自动创建 init/挂载点被误判为应用写入的问题。构建时使用可配置的可信 Python 包镜像源，依赖仍按锁文件安装。
- 本轮完成的是本地预览和独立容器验收，没有发布公网服务。真实抖音、小红书新分享链接的在线解析成功率仍待单独验收。

### 首轮验收记录（2026-11-29）

- Python 测试：48 项通过；依赖一致性检查、JavaScript 语法检查、Compose/工作流 YAML 结构检查通过。
- 浏览器：新版 HTML 页面通过桌面与 390px 手机布局检查；受控上游的完整链路测试覆盖抖音视频、抖音/小红书图集、勾选/全选、图片翻页、PNG/MP4 实际下载、视频 2 秒时长/480px 画面、取消解析和错误恢复，无 JavaScript 异常。
- Chromium：已在开发机启动成功；导航过程中执行上下文变化的处理有回归测试。
- Docker 完整验收脚本为 `deploy/test-docker.sh`：检查 Compose 与 JavaScript，构建生产镜像，在只读、非 root、`/tmp` 为 tmpfs 的容器内运行健康检查、Python 测试和 Chromium 浏览器完整链路测试，并验证可写层无变化。脚本不对宿主机发布端口，测试依赖仅安装于 tmpfs。
- 当前开发网络将平台域名解析到非公网地址，真实平台连接被地址校验拒绝。**真实抖音/小红书的联网解析、媒体可用性仍需在服务器出口用新分享链接验收**。未通过降低安全限制来伪造成功，也没有接入第三方解析服务。

浏览器本地验收执行 `python -m tests.browser_smoke`；可选 `--screenshots /absolute/path` 保存截图。测试视频为代码内的人工生成纯色片段，图片也为人工生成样本，不访问真实用户媒体，不需要 ffmpeg 或媒体目录。手动交互验收可运行 `python -m uvicorn tests.fixture_server:app --port 8766 --no-access-log`。受控上游只存在于测试代码，不会进入发布镜像，也不会替代真实平台失败结果。

在 Linux/Docker 主机的仓库根目录运行完整容器验收：

```bash
sh deploy/test-docker.sh /tmp/little-whale-ui-check
```

测试结束自动移除专用测试容器，保留带提交号的镜像和指定目录的界面截图。生产部署仍使用前面的 `docker compose up -d --build`。

GitHub Actions 模板位于 `deploy/github-actions-web.yml.example`。当前 Git 登录凭证缺少 `workflow` 权限，无法代为写入活动工作流；可在 GitHub 网页将该模板添加为 `.github/workflows/web.yml`，或使用具备工作流写入权限的凭证提交。模板启用后会自动运行相同的 Docker 验收并上传界面截图；模板文件本身不会触发 Actions。

## 参考与代码来源

解析器根据本仓库 `lib/local/douyin_parse.dart`、`lib/local/xiaohongshu.dart` 的规则重新实现，保留独立纯函数便于回归测试。调研参考了 [parse-video-py](https://github.com/wujunwei928/parse-video-py)、[XHS-Downloader](https://github.com/JoeanAmier/XHS-Downloader)、[Douyin_TikTok_Download_API](https://github.com/Evil0ctal/Douyin_TikTok_Download_API)、[MediaGet](https://github.com/hotier/MediaGet)、[cobalt](https://github.com/imputnet/cobalt) 的方案；没有引入它们整套下载器、数据库和归档服务。
