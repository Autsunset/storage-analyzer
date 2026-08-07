# Linux 数据布局与分级参考

分析 Linux 扫描结果时读这份。讲"东西存在哪、怎么辨认、归哪一级"。

## 包管理器缓存（系统级）

| 目录 | 装什么 | 典型分级 |
|---|---|---|
| `/var/cache/apt/archives` | APT (.deb) 包缓存 | 🟢 可自动清 |
| `/var/cache/pacman/pkg` | Pacman 包缓存 | 🟢 |
| `/var/cache/dnf` / `/var/cache/yum` | DNF/YUM 包缓存 | 🟢 |
| `/var/cache/zypp` | Zypper 包缓存 | 🟢 |
| `/var/cache/apk` | Alpine APK 缓存 | 🟢 |
| `/var/cache/eopkg` | Solus eopkg 缓存 | 🟢 |
| `/var/cache/xbps` | Void XBPS 缓存 | 🟢 |

清理命令：`apt clean` / `dnf clean all` / `pacman -Sc` / `zypper clean`

## 开发缓存（用户级）

| 路径 | 装什么 | 典型分级 |
|---|---|---|
| `~/.cache/pip` | pip 缓存 | 🟢 |
| `~/.cache/uv` | uv (Python) 缓存 | 🟢 |
| `~/.cache/yarn` | Yarn 缓存 | 🟢 |
| `~/.npm` | npm 缓存 | 🟢 |
| `~/.pnpm-store` | pnpm 缓存 | 🟢 |
| `~/.cargo/registry` | Rust crate 缓存 | 🟢 |
| `~/.rustup/toolchains` | Rust 工具链 | 🟡 多版本需判断 |
| `~/.gradle/caches` | Gradle 构建缓存 | 🟢 |
| `~/.gradle/wrapper` | Gradle Wrapper 分发 | 🟢 |
| `~/.m2/repository` | Maven 本地仓库 | 🟢 |
| `~/.cache/go-build` | Go 构建缓存 | 🟢 |
| `~/go/pkg/mod` | Go 模块缓存 | 🟢 |
| `~/.cache/JetBrains` | IntelliJ/CLion/PyCharm 缓存 | 🟢 |
| `~/.cache/Google` | Chrome 缓存 | 🟢 |
| `~/.cache/mozilla` | Firefox 缓存 | 🟢 |
| `~/.cache/thumbnails` | 文件管理器缩略图 | 🟢 |
| `~/.conda/pkgs` | Conda 包缓存 | 🟢 |
| `~/.local/share/virtualenvs` | pipenv/venv 虚拟环境 | 🟡 含项目依赖 |

## 用户数据

| 路径 | 装什么 | 典型分级 |
|---|---|---|
| `~/.local/share` | 应用数据（Flatpak、Steam、游戏存档等） | 🟡 |
| `~/.config` | 应用配置文件 | 🟡 |
| `~/.local/share/Trash` | 回收站 | 🟡 提示清空 |
| `~/Downloads` | 下载文件 | 🟡；安装包(.deb/.AppImage/.rpm)残留 🟢 |

## 容器与虚拟化

| 路径 | 装什么 | 典型分级 |
|---|---|---|
| `/var/lib/docker` | Docker 镜像/容器/卷 | 🟡 用 `docker system prune` 清 |
| `~/.local/share/containers/storage` | Podman 容器存储 | 🟡 |
| `/var/lib/containers/storage` | Podman 系统容器存储 | 🟡 |
| `~/.var/app` | Flatpak 应用数据 | 🟡 |
| `/var/lib/snapd` | Snap 包存储 | 🟡 |

### Docker 清理命令（写进处置路径，不直接删目录）

```bash
docker system prune -a --volumes   # 删除未使用的镜像、容器、网络、卷
docker builder prune               # 清理构建缓存
```

## Snap / Flatpak 清理

```bash
sudo snap set system refresh.retain=2          # 只保留 2 个版本
flatpak uninstall --unused                      # 删除未使用的 Flatpak runtime
```

## 系统日志（归蓝色，间接释放写 long_term）

| 路径 | 说明 |
|---|---|
| `/var/log/journal` | systemd 日志，用 `journalctl --vacuum-size=100M` 清 |
| `/var/log/*.log` | 各服务日志，用 `logrotate` 管理 |

**不要手删日志文件。** 写进 long_term 建议：
- `journalctl --vacuum-time=7d` 清 7 天前的日志
- `journalctl --vacuum-size=500M` 限制日志总量

## 多挂载点

Linux 常有多个挂载点（`/`、`/home`、`/data`、外接盘等）。磁盘总览会列出所有挂载点，但**分析和清理聚焦根文件系统 `/` 或用户主目录所在分区**——缓存、用户数据、临时文件通常在 `/home`。其他挂载点一般是用户自存资料，归 🟡 让用户自己判断。

## 系统占用（不上灯，归蓝色"系统及其他"）

- `/usr/lib`、`/usr/share`：系统库和共享数据，**不要手删**，用包管理器管理
- `/usr/lib/x86_64-linux-gnu` 等：系统架构库
- `/opt`：第三方软件（Google Chrome、JetBrains Toolbox 等）
- `systemd-coredump` 核心转储：`coredumpctl list` 查看，`coredumpctl clean` 清理

## 辨认"神秘大目录"

- `~/.cache/` 下不明子目录：`ls -la` 看内容，常见为 IDE 或浏览器缓存
- `/var/lib/` 下的大目录：通常是某个服务的数据存储（docker、mysql、postgresql）
- `~/.local/share/` 下 UUID 命名目录：通常是 Flatpak 应用数据，用 `flatpak list` 确认归属
- 确认方法：`dpkg -S <path>`（Debian/Ubuntu）或 `pacman -Qo <path>`（Arch）查包归属

## 删除机制

`server.py` 在 Linux 优先用 `gio trash`（GNOME/GLib 自带），其次 `trash-put`（需装 `trash-cli` 包），最后手动按 FreeDesktop.org Trash 规范移到 `~/.local/share/Trash/`。

| 命令 | 来源 | 安装 |
|---|---|---|
| `gio trash <path>` | GLib2 | 系统自带（GNOME 桌面） |
| `trash-put <path>` | trash-cli | `apt install trash-cli` / `pip install trash-cli` |

无桌面环境的服务器可手动操作 `~/.local/share/Trash/`。
