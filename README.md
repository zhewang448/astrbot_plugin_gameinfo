# 游戏 Wiki 查询 · astrbot_plugin_gameinfo

**优先发送原站词条的正文长截图。** 插件先用公开目录定位条目，再展开网页的可滚动正文，校验落地地址、标题、内容和图片。遇到人机验证、缺失正文或无法截图时，才发送标有“资料摘要”的本地资料卡和原文链接。摘要也不可用时，只发送可确认的条目链接或错误提示，不把验证页当成查询结果。详见[更新日志](./CHANGELOG.md)。

[下载 v1.3.0 安装包](https://github.com/zhewang448/astrbot_plugin_gameinfo/releases/download/v1.3.0/astrbot_plugin_gameinfo-v1.3.0.zip) · [SHA-256 校验文件](https://github.com/zhewang448/astrbot_plugin_gameinfo/releases/download/v1.3.0/astrbot_plugin_gameinfo-v1.3.0.zip.sha256) · [版本说明](https://github.com/zhewang448/astrbot_plugin_gameinfo/releases/tag/v1.3.0)

## 指令和示例

| 指令示例 | 其他写法 | 资料来源 |
| --- | --- | --- |
| `/srinfo 卡芙卡` | 崩铁wiki查询、星穹铁道wiki查询、星铁wiki查询、崩坏星穹铁道wiki查询 | 米游社·崩坏：星穹铁道 |
| `/ysinfo 钟离` | 原神wiki查询 | 米游社·原神 |
| `/zzzinfo 安比` | 绝区零wiki查询 | 米游社·绝区零 |
| `/fzinfo 阿米娅` | 方舟wiki查询、明日方舟wiki查询 | [PRTS](https://prts.wiki/w/干员一览) |
| `/wwinfo 今汐` | 鸣潮wiki查询 | [鸣潮 Wiki](https://yuanaruru.com/wuwa-wiki/zh-cn/resonators/) |
| `/endfieldinfo 陈千语` | 终末地wiki查询 | [华法琳 Wiki](https://warfarin.wiki/cn/operators) |
| `/issacinfo 硫磺火` | isaacinfo、以撒wiki查询 | [以撒图鉴](https://isaaccodex.com/zh/items)、[Rebirth Wiki](https://bindingofisaacrebirth.wiki.gg/) |
| `/infohelp` | gameinfo帮助 | 本地帮助图与示例 |
| `/getscreenshot URL` | 无 | 可选的管理员网页截图，默认关闭 |

命令和参数之间留空格。实际前缀、启用范围、权限以 AstrBot 配置为准。保留原来的 `issacinfo` 拼写，也接受 `isaacinfo`。例如：

- `/isaacinfo 001`：按道具编号查悲伤洋葱。饰品用 `t1`，角色用 `p0`，卡牌用 `卡牌1`，带空格的英文名如 `The Fool` 也可以直接输入。
- `/以撒wiki查询 以撒`、`/鸣潮wiki查询 漂泊者`：有多个含义时显示编号。发起人须在原会话回复数字，或输入“取消”。初始等待 60 秒，输入无效时重新计时。选择编号与条目来自同一份候选快照；需要再查详情时会复核目标链接。
- 以撒优先截取中文独立详情页；只有图鉴条目的道具和饰品则截取原站选中的详情面板，长度随内容而定。角色和卡牌等可能只有 Rebirth Wiki 正文或摘要。优先使用完整官方名称。别名与数字 ID 因游戏而异。资料卡是摘录而非整站镜像，完整数值、版本差异及详细机制请打开返回的原文链接。

## 安装与升级

请复制整个插件目录到 AstrBot 的 `data/plugins/astrbot_plugin_gameinfo/`，不要嵌套同名目录。除 `metadata.yaml`、`_conf_schema.json`、`requirements.txt` 和 `assets/help.png` 外，以下代码文件须成套部署：

- `main.py`、`gameinfo_utils.py`：命令、交互、缓存和可选管理员截图。
- `wiki_lookup.py`：异步请求、并发合并、数据校验和缓存。
- `hoyo_source.py`、`terra_source.py`、`isaac_source.py`：分别处理米游社三款、鸣潮与两款方舟、以撒。
- `wiki_screenshot.py`：用 Playwright 在独立页面截取原网页正文，只接受适配器支持的词条地址。
- `wiki_card.py`：截图不可用时，才用 Pillow 和中文字体把已有资料排版为 PNG。

在**运行 AstrBot 的 Python 环境**中进入插件目录，安装 [requirements.txt](./requirements.txt) 中的依赖，然后重载插件：

```sh
python -m pip install -r requirements.txt
python -m playwright install chromium
```

第二步用于准备原网页截图所需的浏览器。插件优先使用 Playwright 的 Chromium，找不到时还会尝试已安装的 Edge（Windows）和 Chrome；已有可用浏览器时可跳过第二步。Wiki 不依赖 Selenium 驱动，也不需要开启 `/getscreenshot`。Windows 可使用微软雅黑，Linux 可安装 Noto Sans CJK 中文字体。没有可用字形或图片生成失败时，仍会发送文字资料和原文链接。

## 配置

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `browser_type` | `chrome` | 可选 `chrome`、`edge`、`firefox`。 |
| `driver_path` | 空 | 填写与浏览器匹配的驱动程序路径，而非浏览器路径。留空或路径不存在时会尝试自动安装，可能需要联网。 |
| `keep_temp_time` | `60` | 原网页截图与资料卡缓存时长，单位为分钟。设为 `0` 时每次生成独立的临时图片，不复用。 |
| `enable_getscreenshot` | `false` | 仅控制管理员网页截图命令，不影响七款游戏的 Wiki 查询。 |
| `disable_browser_sandbox` | `false` | 仅对 Chrome / Edge 生效。开启会禁用浏览器沙箱，建议保持关闭。 |

Windows 下的驱动文件通常为 `chromedriver.exe`、`msedgedriver.exe` 或 `geckodriver.exe`。只有管理员网页截图使用 Selenium，`browser_type`、`driver_path` 和 `disable_browser_sandbox` 均只影响该命令。

**网页截图权限**：`/getscreenshot` 默认关闭，启用后仍要求管理员权限。插件会检查输入地址及其解析结果，并在导航后、截图前复查浏览器当前地址。复查不能阻止浏览器已经发出的请求，也不覆盖页面的每个子资源。不要把它当作网络隔离措施；不需要时保持关闭。

## 查询、缓存与故障处理

- 查询使用异步连接池。同一游戏的相同查询共享进行中的请求；单次目录或详情查询限时 28 秒，网页截图单独限时 34 秒，候选选择时间另计。相同地址合并截图，最多同时截两页。超过 16,000 像素的长图按原网页坐标分段截图、无缩放拼接，避免浏览器重复绘制；鸣潮属性表关闭滚动淡入效果，避免离屏留白。遇到 403、429 或明确的验证页时，该站暂停截图 10 分钟，其间仍可使用已有摘要。停用插件会取消查询与选择任务、关闭会话并释放浏览器。
- 只缓存校验通过的正向结果，最多 128 个查询，热缓存不超过 15 分钟。上游临时故障时，允许返回同一词条、带有缓存标记的完整资料，最久不超过配置时长和 1 小时中的较小值。各数据源的公共索引独立复用，不记录用户身份。
- 图片位于 `data/plugin_data/astrbot_plugin_gameinfo/cache/`，网页按地址、图卡按内容分别缓存；不会命中旧版截图，也不会因为缓存了资料卡而跳过下次网页截图。过期、缺失、空图片不会复用。清理由请求触发，间隔至少 10 分钟。
- `keep_temp_time=0` 禁用结果和图片复用。一次性 Wiki 图片和可选的管理员截图使用独立文件；支持事件托管时由 AstrBot 在发送后清理，否则延迟回收。不会把共享图片登记为临时文件。

| 现象 | 建议 |
| --- | --- |
| 插件未出现或命令无响应 | 检查插件目录、依赖、加载日志、会话启用范围及命令前缀。 |
| 未找到词条 | 核对游戏、正式名称及编号类型。并非所有社区昵称、剧情条目或新版本内容都有索引。 |
| 资料源暂时不可用 | 检查相应站点的网络、限流和接口变化。不要在机器人里输入验证码、Cookie 或账号密码。 |
| 只收到资料摘要，没有原网页 | 检查浏览器是否已安装、站点是否限制访问、页面结构是否改变。独立浏览器页面不使用用户登录状态。 |
| 返回文字没有图卡 | 检查 Pillow 和中文字体；确认插件数据目录可写。 |
| 管理员截图失败 | 该指令与 Wiki 独立，需要启用开关、管理员权限和可用浏览器驱动。 |

## 开发验证

请在 `test` 分支运行下列检查。`tests/` 只保存在 `test`；`main` 不含测试目录，CI 会先核对两个分支的其他文件一致，再临时读取测试。

在开发环境安装依赖、pytest 和 Ruff 后，从插件根目录运行：

```powershell
python -B -m pytest -q -p no:cacheprovider
python -B -m ruff check --no-cache .
python -B -m ruff format --no-cache --check .
```

以上是离线测试，包含验证页拒收、命令及别名、旧缓存隔离、并发取消、词条解析、多人选择、图卡与文字回退。实际资料源可另行检查：

```powershell
python -B tests/check_wiki_live.py
```

该命令访问公开站点，核对七款游戏的原网页截图、样例标题、来源和备用卡片。wiki.gg 的愚者样例允许仅返回摘要，其他样例必须截到正文。脚本不使用机器人凭据、不发送消息，且不随 pytest 自动运行。它不能替代 AstrBot 的实际命令联调。

## 实现参考

- [HoYoGet-Plugin](https://github.com/YUYUYUYU2147/HoYoGet-Plugin/blob/fdde3c9ee93d60d22ddca1e5516adfbc93341421/apps/common/wiki/mihoyo_agents.js#L20-L52)：从各游戏的米游社百科目录取得词条 ID，再定位详情页。
- [nonebot-plugin-htmlrender 示例](https://github.com/kexue-z/nonebot-plugin-htmlrender/blob/39ae545dc7babcce37b59759283f9b0c760b3c94/examples/screenshot/plugins/screenshot/__init__.py#L13-L35) 与 [QQ Wiki 截图插件](https://github.com/uitok/nonebot-plugin-dst-qq/blob/bc21a645903d503b69028906c819542b705ca977/nonebot_plugin_dst_qq/wiki_screenshot.py#L493-L542)：截取网页正文容器，而不是网页首屏。本插件单独处理米游社内部滚动区和以撒图鉴的选中面板。

## 以撒资料署名

道具及饰品效果摘要来自 [Isaac Codex 开放内容](https://isaaccodex.com/zh/open-content)，原始资料由 [The Binding of Isaac: Rebirth Wiki](https://bindingofisaacrebirth.wiki.gg/) 贡献者提供，Isaac Codex 翻译、改编；部分角色、卡牌等条目按原 Wiki 另行整理中文摘要。插件对资料作筛选、分段和图卡排版。此类改编资料按 [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) 共享，须保留来源和署名。许可不涵盖游戏美术或其他独立来源。

## 访问统计

<a href="https://count.getloli.com/"><img src="https://count.getloli.com/get/@:astrbot_plugin_gameinfo?theme=rule34"></a>

## ⭐ Stars

> [!TIP]
> 如果本项目对您的生活 / 工作产生了帮助，或者您关注本项目的未来发展，请给项目 Star，这是我维护这个开源项目的动力 <3>
