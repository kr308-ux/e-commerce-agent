# 紫鸟达人建联内存问题交接（已采用重建保护）

更新时间：2026-09-19（Asia/Shanghai）
项目目录：`/Users/kr/Documents/work/project/e-commerce-agent`
当前分支：`dev`

## 给接手会话的首条指令

> 请先阅读本交接文档，保留当前未提交改动。刷新实验第 8 位发生驱动与渲染进程断连后，用户已明确授权按重建浏览器方式修复。正式流程采用每 2 位或 JS 堆达到 700 MiB 后关闭旧店铺浏览器，下一位自动重建；验证仍只做无发送模拟，不把模拟结果计为真实发送。

## 用户目标与边界

- 原问题发生在用户的 Windows 电脑：连续处理约 23 位达人后，紫鸟内的 TikTok Shop 标签页显示“内存不足，无法打开此网页 / Out of Memory”；用户观察到该标签内存逐渐涨到约 2 GB。
- 本机（macOS）使用最新导入批次 `fass1.xlsx`（41 位达人）做**无发送模拟**，目的是复现、量化内存增长；不发送私信、邀请或合作卡片，不把模拟结果写为真实建联成功。
- 用户希望内存维持在 1 GB 以内。注意目前采集的是 `JSHeapUsedSize`，不是标签页总内存或浏览器进程 RSS；“JS 堆小于 1 GB”不能直接证明“标签页总内存小于 1 GB”。
- 最新要求：用户已选择重建浏览器方式修复，允许在达人之间关闭并重开店铺浏览器。浏览器可放后台，但不要每一步反复最小化；尊重用户手动切换窗口。此前“不要重建”仅适用于已结束的刷新比较实验。

## 已验证事实

1. 不回收、连续复用“查找达人”页面时，先前本机无发送模拟观察到 JS 堆随达人处理逐渐增长：第 1 位约 594 MB，第 29 位约 3.9 GB，接近第 30 位时 Selenium 报 `tab crashed`。这支持“长期复用页面/渲染进程导致资源累积”的判断，但尚不能排除页面自身或紫鸟内核的其他因素。
2. 已实现的基线保护是在每 2 位达人后或 JS 堆达到 700 MB 时关闭店铺浏览器，让下一位重新建立会话。六位达人无发送验证的报告在 [`logs/2026-09-18/creator-memory-simulation-101229.json`](../logs/2026-09-18/creator-memory-simulation-101229.json)：处理后的 JS 堆约为 395、567、566、704、389、407 MB；第 4 位后重建，降至约 389 MB。该报告是 6 位的小样本，且 704 MB 是 JS 堆，不是总内存；3 位走通聊天页核验，3 位因未出现精确搜索候选项失败，全部标记为未发送。
3. 刷新测试报告在 [`logs/2026-09-19/creator-memory-simulation-224947.json`](../logs/2026-09-19/creator-memory-simulation-224947.json)。计划 12 位，实际处理 8 位；第 2、4、6 位后刷新。刷新前后 JS 堆分别为 527.9→393.0、669.3→519.0、673.3→972.0 MB。第三次刷新后 DOM 节点 26,000、文档 42、事件监听器 9,854，均高于刷新前。第 7 位后 JS 堆回落至 536.3 MB，但第 8 位出现 `InvalidSessionIdException`，错误包含与渲染进程断连；标签清理失败后命令停止。8 位中 6 位走通聊天页核验、2 位未走通；全部无发送。此次未调用店铺重建。
4. 测试前同一紫鸟渲染进程 RSS 约 164 MiB，停止后约 1,222 MiB；目前未精确映射该进程与具体标签页，不能当成精确的标签页总内存。刷新方案在本次有限样本中未表现出稳定回落，且出现断连；不建议据此替换生产重建策略。
5. 已将 `_switch_to_window()` 中的提前最小化移除，窗口只在 `open_find_creators()` 成功验收后尝试最小化一次；即使最小化失败也不会在每步重试。相关工作流 55 项测试与内存保护 3 项测试通过。初次打开页面超时是否由提前最小化造成，仍无直接证据。
6. 2026-09-20 使用当前代码再次完成 4 位达人、每 2 位重建一次的无发送验收，报告在 [`logs/2026-09-20/creator-memory-simulation-002154.json`](../logs/2026-09-20/creator-memory-simulation-002154.json)。第 2 位后旧浏览器按 `CREATOR_BATCH_LIMIT` 关闭，下一会话启动后的 JS 堆约 419.5 MB（关闭前约 556.1 MB）；第 4 位后再次正常关闭。4 位中 2 位走通聊天页核验，2 位因未出现精确同名候选项安全跳过，标签清理与重建均无异常，全部无发送。内存保护现在还会核验采样页确为 `/connection/creator` 或 `/affiliate/creator`；找不到目标页时按指标不可用处理并重建，避免误采样卖家首页而低估内存。

## 当前代码状态

以下为工作树中的**未提交改动**，接手时先运行 `git status --short`，不要覆盖或回滚：

- `web-ui/creator_contact/services/browser_memory_guard.py`：生产流程中的 JS 堆/达人数量阈值保护，当前动作是**重建**店铺浏览器，不是刷新。
- `web-ui/creator_contact/services/contact_runner.py`：每位达人完成后调用内存保护并保存证据；正式合作卡片阶段也限制批次大小，先保存结果再回收，回收失败则停止后续目标。
- `ziniao-automation/src/ziniao_automation/config.py`：默认 700 MB、每 2 位回收一次；`ZINIAO_BROWSER_BACKGROUND_MODE` 配置。
- `ziniao-automation/src/ziniao_automation/mcp_server.py`：传递后台模式。
- `ziniao-automation/src/ziniao_automation/actions/creator_contact.py`：后台窗口控制；已去除 `_switch_to_window()` 的提前最小化，真实模拟成功进入达人循环。
- `web-ui/creator_contact/management/commands/simulate_creator_memory.py`：只读/无发送导航测试；新增 `--recycle-mode restart|refresh|none` 和每两位后的刷新采样。刷新路径调用 `driver.refresh()`，再验收 `open_find_creators()`；不会主动调用 `shutdown_store()`，且刷新模式只附加现有店铺浏览器，不会在缓存失效时新建。
- `web-ui/creator_contact/management/commands/recycle_ziniao_browser.py`：手工关闭指定店铺浏览器的命令，重建方案验证可使用。
- `web-ui/creator_contact/tests/test_browser_memory_guard.py`：重建保护的单元测试，包括无法确认达人搜索页时的失败关闭行为。
- 本机 `.env` 中 `ZINIAO_BROWSER_BACKGROUND_MODE=true`（敏感配置文件，不提交、不复制内容到文档）。

刷新未接入正式流程。模拟的 restart 模式已改为调用与正式流程相同的 `BrowserMemoryGuard`；内存不可用会提前回收，旧调试端点退出后才确认回收成功。测试报告现在启动时即创建，并在初始页面失败或手工中断时记录停止原因。配置和验证命令参见 [`ziniao-automation/README.md`](../ziniao-automation/README.md)。

## 刷新实验历史现场（重建后 PID 和调试端口已变化）

- 紫鸟 WebDriver 主进程：`127.0.0.1:16851`，本次启动时 PID 19790，参数包含 `--run_type=web_driver --ipc_type=http --port=16851`。
- 当前店铺浏览器调试端口：`127.0.0.1:56050`，本次启动时 PID 19875；`temporary/ziniao-browser-status.json` 记录 `status=ready`、`homePageReady=true`。之前用过的登录状态仍在，但再次使用前应重新检查，不能只依赖状态文件。
- `:8000` 有单独运行的 Django `runserver`（本次观察 PID 85688），不是本次刷新实验启动的；不要因清理实验端口而误停。
- 这些 PID 和端口是瞬时状态，接手时必须重新核对。前一轮“关闭所有测试端口”的请求当时已完成；上面两个紫鸟端口是为本轮刷新测试新开的。

## 刷新比较的历史复现步骤（当前修复已采用 restart）

1. 只读检查工作树、进程和端口；确认当前紫鸟店铺会话可附加、登录仍有效。不要以旧 PID 做任何结束进程操作。
2. 修正并验证“仅在首次成功打开查找达人页后最小化一次”的行为。重点处理 `_switch_to_window()` 的提前最小化；不要在每一步反复调用最小化，也不要不断把窗口置前。
3. 先运行相关语法与单元测试。只要是刷新比较，就不要调用 `recycle_ziniao_browser`，也不要在实验中选择 `restart` 模式。
4. 用当前导入批次做有限样本的刷新无发送实验（例如 12 位，每 2 位刷新），逐位记录刷新前后 `JSHeapUsedSize`、DOM 节点、文档数、事件监听器数、标签数量和异常。命令示例：

   ```bash
   PYTHONUNBUFFERED=1 .venv/bin/python web-ui/manage.py simulate_creator_memory \
     --import-task-id 89f956682b9a48e4b3c13027c3d76a04 \
     --limit 12 --recycle-mode refresh --recycle-after-creators 2
   ```

5. 与上面的重建基线比较：刷新后是否明显回落、是否继续逐位累积、是否出现 `tab crashed`。若要声称“标签页总内存 <1 GB”，还需测渲染进程的 RSS/私有内存，不能只引用 JS 堆。
6. 先向用户报告测试数据和结论。若刷新不能稳定控制内存，则保留重建策略；若刷新表现更好，也应在获准改变正式流程后再调整生产保护，并补充失败回退逻辑与长期运行验证。

## 安全注意

- 整个比较实验必须保持无发送：不输入或发送消息，不点邀请/卡片最终按钮；模拟失败不做真实重试发送。
- 不在文档、命令或日志中暴露紫鸟账号密码、Cookie、令牌、私信内容等敏感信息。
- 不把旧的 [`docs/ziniao-contact-handoff.md`](ziniao-contact-handoff.md) 中历史店铺 ID、分支或“已发送”记录当成本轮实验状态；那是另一个时间点的业务交接。
