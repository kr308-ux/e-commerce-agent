# 紫鸟 Selenium 自动化

本模块依据紫鸟官方 WebDriver 流程连接本地紫鸟 V6 客户端：

1. 以 `--run_type=web_driver --ipc_type=http --port=...` 启动客户端；
2. 调用 `updateCore`，等待店铺内核就绪；
3. 调用 `getBrowserList`，读取当前子账号已授权店铺；
4. 优先验证缓存的 `debuggingPort` 与 DevTools browser UUID；仅缓存失效时调用
   `startBrowser`；
5. 使用内核自带或紫鸟官方 CDN 提供的匹配版本 ChromeDriver；
6. Selenium 通过 `127.0.0.1:{debuggingPort}` 附加到店铺窗口。

> 硬约束：本项目只能使用
> `--run_type=web_driver --ipc_type=http --port=...` 主进程打开紫鸟。禁止先启动普通
> 紫鸟工作台、从普通工作台点击“启动”打开店铺，禁止直接启动店铺 Chromium，也不能
> 用普通浏览器或人工操作替代自动化终态验收。macOS 和 Windows 连接前都会同时校验
> 本地 HTTP 端口和主进程参数；任一不匹配都会失败关闭。Windows 通过 CIM 读取精确
> `ziniao.exe` PID、路径和命令行，不再按进程名批量结束。

## 配置

将以下变量放入项目根目录的本地 `.env`，不要提交真实值：

```dotenv
ZINIAO_COMPANY=
ZINIAO_USERNAME=
ZINIAO_PASSWORD=
ZINIAO_CLIENT_PATH=/Applications/ziniao.app
ZINIAO_SOCKET_PORT=16851
ZINIAO_REQUEST_TIMEOUT_SECONDS=120
ZINIAO_CORE_TIMEOUT_SECONDS=600
ZINIAO_DRIVER_DIR=temporary/ziniao-webdrivers
ZINIAO_REUSE_BROWSER_SESSION=true
ZINIAO_PRIVACY_MODE=false
ZINIAO_BROWSER_SESSION_DIR=temporary/ziniao-browser-sessions
ZINIAO_BROWSER_PROBE_TIMEOUT_SECONDS=2
ZINIAO_BROWSER_LOCK_TIMEOUT_SECONDS=30
ZINIAO_BROWSER_HOME_TIMEOUT_SECONDS=60
ZINIAO_BROWSER_HOME_STABLE_SECONDS=2
# 0 表示登录/验证码页面可一直等待，正数表示最长等待秒数
ZINIAO_BROWSER_LOGIN_WAIT_SECONDS=0
ZINIAO_BROWSER_MAX_JS_HEAP_MB=700
ZINIAO_BROWSER_RECYCLE_AFTER_CREATORS=2
ZINIAO_BROWSER_BACKGROUND_MODE=false
ZINIAO_BROWSER_STATUS_PATH=temporary/ziniao-browser-status.json
ZINIAO_CONTACT_STORE_ID=
```

HTTP 单次超时不得低于 120 秒。驱动下载到 Git 忽略的 `temporary/` 目录，并按紫鸟
配置中的 SHA-1 校验。`ZINIAO_CONTACT_STORE_ID` 供 Django 达人联系页面选择目标
店铺；直接 CLI 仍以 `--store-id` 为准。凭据不会出现在 CLI 输出、异常信息或日志中。

默认会把 `startBrowser` 返回的调试端口和 DevTools browser UUID 按店铺写入
`temporary/ziniao-browser-sessions/`。后续独立 Agent 进程会先验证 UUID，再附加
同一个浏览器，并通过 CDP 激活上一次保留的“查找达人”标签页。设置
`ZINIAO_REUSE_BROWSER_SESSION=false` 可临时关闭跨进程复用。
`ZINIAO_PRIVACY_MODE=true` 会让 WebDriver 通过紫鸟官方 `privacyMode` 启动店铺，
使用 `chrome_anonymous_<店铺ID>` 临时环境，不加载原店铺环境的持久化站点数据。

Django 统一启动脚本会在服务端进程启动后执行 `prepare_ziniao_browser`：它附加或
启动目标店铺浏览器，验收一个已完成加载的 TikTok Shop 店铺首页标签页，把无敏感信息
的就绪状态写入 `ZINIAO_BROWSER_STATUS_PATH`，随后只断开本地 Selenium 驱动并保留
店铺浏览器。后续任务会复用相同 DevTools 端点，不会因每个任务重复启动固定端口。
如果页面要求登录、验证码或其他人工验证，预启动命令会保持浏览器、端口和店铺锁并
暂停后续 Worker 启动；用户直接在已打开的店铺浏览器完成验证后，首页验收会自动继续。
`ZINIAO_BROWSER_LOGIN_WAIT_SECONDS=0` 表示一直等待，也可设置正数限制最长等待时间。

Django 正式建联流程默认每处理 2 位达人，或页面 JS 堆达到 700 MiB 后，关闭当前
店铺浏览器并清除会话缓存；下一位通过紫鸟接口自动建立新会话。内存采样失败也会
触发提前回收。招呼语/邀请结果会先保存，回收不会重新执行已完成的发送；正常搜索
无候选项仍按数量计入，不会单独触发重建。合作卡片阶段同样分为最多 2 位一批，
批次结果保存后检查内存并回收。关闭旧浏览器失败会停止任务，并保留已完成结果。

上述两个阈值均可通过 `.env` 调整为正整数。保护发生在达人或卡片批次之间，
`JSHeapUsedSize` 不是进程 RSS，不能据此保证处理过程的标签页总内存始终小于 1 GB。
`ZINIAO_BROWSER_BACKGROUND_MODE=true` 时，新建店铺窗口在查找达人页验收后只尝试
最小化一次，复用会话时尊重用户的窗口状态。该保护由 Django 任务调度器执行，
直接调用单个自动化 CLI/MCP 不会自动获得整批任务的计数保护。

使用正式内存保护逻辑进行无发送验证：

```bash
.venv/bin/python web-ui/manage.py simulate_creator_memory \
  --limit 12 --recycle-mode restart --recycle-after-creators 2
```

报告写入 `logs/YYYY-MM-DD/creator-memory-simulation-*.json`，包含每位达人前后
JS 堆、DOM 指标、回收原因、旧端点关闭确认和重建后的内存。模拟不会写入真实建联结果。

## 命令

```bash
export PYTHONPATH="$PWD/ziniao-automation/src"

# 正常退出现有紫鸟主进程并以 WebDriver 模式重启，然后列店铺
.venv/bin/python -m ziniao_automation list --restart-client

# 唯一店铺可省略筛选；多个店铺必须指定 ID 或精确名称
.venv/bin/python -m ziniao_automation probe
.venv/bin/python -m ziniao_automation probe --store-id 123456
.venv/bin/python -m ziniao_automation probe --store-name "店铺名称"

# 打开可见店铺窗口，显示连接浮层并滚动，停留 45 秒供人工观察
.venv/bin/python -m ziniao_automation watch --duration 45

# 持续保持店铺窗口和 Selenium 会话，按 Ctrl+C 才关闭
.venv/bin/python -m ziniao_automation watch --keep-open
```

未配置 `.env` 时，可在本地终端临时使用 `--prompt` 交互输入。`probe` 只验证连接，
不会点击、提交或修改店铺数据，并在验证后结束 Selenium 会话和店铺窗口。`watch`
同样不修改远端数据，只增加临时本地浮层并滚动页面，演示结束后自动关闭测试会话。
使用 `--keep-open` 时，店铺窗口与 Selenium 会话会持续运行，适合人工观察和调试；
停止进程时会自动移除浮层并调用 `stopBrowser`。

## 联系达人调试流程

逐步执行到指定验收点，并保持窗口：

```bash
PYTHONPATH=ziniao-automation/src .venv/bin/python -m ziniao_automation \
  --prompt contact-creator \
  --store-id 27850427216664 \
  --creator delaneykreusel \
  --through-step 5 \
  --keep-open
```

步骤 2 会输入用户名、点击下拉候选项并下滑验收搜索结果卡片；步骤 3 点击该结果
卡片进入详情；步骤 4 打开私信抽屉；步骤 5 在新标签页打开聊天。这五步不会输入或
发送消息。

后续步骤为：

6. 同时核验聊天页顶部用户名与 URL 中动态发现的 `creator_id`；如传入预期 ID，再做精确断言；
7. 查重后原样发送 `--greeting-message`，核验 SHA-256 和完整消息气泡；
8. 打开并验收“定向合作”页签；
9. 打开“发送其他邀请开展合作”弹窗，并再次核对目标达人；
10. 精确选择邀请，但不点击最终“邀请”；
11. 在所有前置步骤成功后点击一次最终“邀请”，点击调用成功返回后立即关闭本达人
    详情/聊天标签并回到可复用的查找达人页；不等待瞬时 toast 或右侧合作卡片同步。

第 7 和 11 步是远端写操作，CLI 默认不会执行。必须分别提供显式确认：

```bash
# 只确认聊天对象，不写入远端
PYTHONPATH=ziniao-automation/src .venv/bin/python -m ziniao_automation \
  --prompt contact-creator \
  --store-id 27850427216664 \
  --creator delaneykreusel \
  --through-step 6

# 完整发送流程；只能在用户已明确授权时使用
PYTHONPATH=ziniao-automation/src .venv/bin/python -m ziniao_automation \
  --prompt contact-creator \
  --store-id '<精确店铺ID>' \
  --creator '@目标达人' \
  --invitation-name '<精确定向合作名称>' \
  --greeting-message '<任务快照中的完整招呼语>' \
  --through-step 11 \
  --confirm-send-greeting \
  --confirm-send-invitation
```

`--creator-id` 是可选的预期值；未提供时，工作流以新聊天页 URL 动态发现的
`creator_id` 为准，不能用导入表格中的其他字段猜测。

工作流会对相同招呼语和已创建邀请执行幂等检查。最终邀请按钮点击调用成功返回后，
第一阶段只接受以下中间证据：

- 最终邀请按钮已点击一次，或页面此前已存在同一邀请；
- 达人详情页和 `Cooperation Chat` 标签均已关闭；
- 查找达人标签仍存在，已经切回该标签，并且搜索框可用。

标签清理证据对应
`creatorDetailTargetGone=true`、`creatorTabsClosed=true`、`searchTabKept=true`、
`returnedToFindCreators=true`、`findCreatorsSearchReady=true`。该阶段只记录
`INVITATION_COMPLETED`，并立即写入店铺级达人去重记录；同一店铺下后续商品或合作
项目都不会再次选择该达人。

所有达人邀请完成后，Django 用一次
`accepted_card_runner --creators-json '[...]'` 调用复用同一店铺浏览器和项目页。
每位达人必须在精确 `invitationGroupId` 的项目成员列表中唯一存在，聊天对象必须精确
匹配，合作卡片发送后还必须取得 React 消息的服务端 ID 和送达状态。只有这组终态证据
完整时才把任务目标标记为最终成功，但不改变邀请阶段已经写入的去重记录。

生产联系任务由确定性状态机按固定顺序调用 `ziniao-contact` MCP，正常步骤不调用
大模型。可恢复步骤第一次失败后恢复上一成功检查点并确定性重试当前步骤一次；
第二次仍失败才进入模型阶段。查找达人前会尝试关闭页面遮挡按钮，并使用导入达人 ID
原文搜索（不添加 `@`）。模型阶段先从 CDP Accessibility Tree 经本地规则筛出
少量候选；AX 无法安全确认时再用裁剪后的可交互 DOM（不含截图）补充。DeepSeek V4 Pro
只能返回当前快照中的 `candidateId`，不能生成 CSS、XPath 或 JavaScript；定位器由
本地生成并通过唯一、可见、可用校验。元素实际点击成功后，定位器写入
`ZINIAO_ADAPTIVE_LOCATOR_PATH`（默认
`temporary/ziniao-adaptive-locators.sqlite3`）。同一页面目标最多保留 3 条，
按成功率、最近成功时间和稳定性排序，结构匹配失败时自动尝试下一条，连续 3 次失败
的条目停用。固定定位器和已学习定位器在同一个完整等待窗口内联合轮询，每轮仍优先
固定定位器；页面渲染期间的临时 miss 不扣分，只有完整等待超时后，才对本轮实际
尝试过的每条缓存定位器各记录一次结构失败，然后进入 AX/DOM 候选自愈。

运行日志按 `Asia/Shanghai` 日期写入 `logs/YYYY-MM-DD/`。确定性流程及每个 MCP
操作的完整输入、输出写入 `regular/`，OpenCode 与 DeepSeek 的提示词、DOM 输入、
原始响应、耗时和错误写入 `model/`；密码、Cookie、Authorization 和 API Key
统一脱敏。常规点击前随机等待 1–2 秒，最终确认邀请按钮点击前固定等待 3 秒，
普通页面刷新前随机等待 5–8 秒。第 8 步已打开定向合作但缺少“发送其他邀请开展合作”
时固定等待 3 秒，只允许刷新一次；刷新后仍失败才进入 AX/DOM 模型兜底。

下面的 OpenCode 脚本只保留给人工调试，并在验收完成后重新打开最终聊天页：

```bash
./scripts/run-ziniao-contact-agent-macos.sh \
  --store-id 27850427216664 \
  --creator delaneykreusel \
  --keep-open
```

脚本只在本地终端提示输入紫鸟凭据；密码使用隐藏输入，并仅通过子进程环境传给
MCP，不进入命令参数、源码或 OpenCode 提示词。按 Ctrl+C 会安全关闭持续调试会话。
Agent 同样默认停在第 5 步；远端发送必须指定 `--through-step`、任务招呼语和对应
的显式确认参数。若调用方已有预期聊天 `creator_id`，可以额外传入进行强断言。

## AXTree 覆盖验证

独立诊断脚本会依次采集店铺首页、查找达人、达人详情、聊天标签页和邀请弹窗，
比较主 frame 与子 frame 的 Chrome AXTree 和可见交互 DOM，并生成页面级及汇总
JSON 报告。脚本会打开私信抽屉、定向合作页签和邀请弹窗，但不会输入招呼语，
也不会点击发送或最终“邀请”按钮。

```bash
PYTHONPATH=ziniao-automation/src .venv/bin/python \
  -m ziniao_automation.scripts.verify_ax_tree_coverage \
  --store-id '<精确店铺ID>' \
  --pages store_home,find_creators,creator_detail,chat_tab,invitation_modal \
  --creator '@目标达人' \
  --output reports/ax_coverage_full.json
```

查找达人页会分别保存初始、AI 搜索关闭后、候选项出现后和搜索结果出现后的快照，
因此瞬时出现的 T-05 和 T-06 不会因后续页面重绘而被误报。若要精确验证已发送
消息气泡 T-15，可额外传入 `--message '<完整招呼语>'`；不传时该目标记为
`not_testable`，不计入 AX 命中率分母。

已经手动打开目标状态时可使用 `--skip-navigation`。该选项只适合采集当前页面，
通常应与单个 `--pages` 值配合使用：

```bash
PYTHONPATH=ziniao-automation/src .venv/bin/python \
  -m ziniao_automation.scripts.verify_ax_tree_coverage \
  --store-id '<精确店铺ID>' \
  --pages invitation_modal \
  --skip-navigation \
  --output reports/ax_coverage_modal.json
```

## MCP 工具与服务端调用

当前 `ziniao-contact` MCP 的业务工具依次为
`ziniao_open_find_creators`、`ziniao_search_creator`、
`ziniao_open_creator_detail`、`ziniao_open_message_panel`、
`ziniao_open_chat_new_tab`、`ziniao_verify_chat_recipient`、
`ziniao_send_greeting`、`ziniao_open_target_collaboration`、
`ziniao_open_other_invitation_dialog`、`ziniao_select_invitation`、
`ziniao_send_selected_invitation`；
前后另有 `ziniao_connect`、`ziniao_disconnect`。

`ziniao_send_greeting` 接收 `greetingMessage`、`greetingSha256` 和
`confirmSendGreeting=true`，不再只允许某一段硬编码文案。最终邀请要求
`confirmSendInvitation=true`，按钮点击证据只作为第一阶段完成凭据；卡片终态由
批量 `accepted_card_runner` 独立验收。

Django 定向合作同步 Worker 调用只读入口：

```bash
PYTHONPATH=ziniao-automation/src .venv/bin/python \
  -m ziniao_automation.collaboration_sync_runner \
  --store-id '<精确店铺ID>' \
  --json
```

成功输出顶层 `{success, storeId, options, errorCode, errorMessage}`；`options` 只包含
从联盟“定向合作”页读取并验收的进行中选项。该入口不交互提示凭据，生产 Worker 必须
通过环境变量提供 `ZINIAO_COMPANY`、`ZINIAO_USERNAME` 和 `ZINIAO_PASSWORD`。
同步入口只附加跨进程缓存中的现有店铺浏览器，不会在缓存缺失时重新调用
`startBrowser`；若当前只有已登录店铺首页，会在同一浏览器临时标签中进入联盟，
同步后关闭临时标签并恢复原活动标签页。

## 作为 Python 模块使用

```python
from ziniao_automation.client import ZiniaoClient
from ziniao_automation.config import ZiniaoSettings
from ziniao_automation.session import SeleniumStoreSession

settings = ZiniaoSettings.from_env()
client = ZiniaoClient(settings)
client.update_core()
store = client.list_stores()[0]

with SeleniumStoreSession(client, settings, store) as session:
    driver = session.driver
    # 在此实现具体 Selenium 自动化动作。
```

业务脚本应放在 `ziniao-automation/src/ziniao_automation/actions/`，并遵循最小权限、
显式店铺选择和可重试但不重复提交的原则。
