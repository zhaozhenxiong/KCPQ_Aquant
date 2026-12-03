# KCPQ 大盘与周期图表验收

## 结果

final result: passed

本轮验收覆盖大盘主题统一、八张折线缩略卡片、多指数日线叠加、特征联动，以及指标 IDE 的日、周、月、季、半年周期。

## 视觉依据

- 主题参考为 [现有指标工作区](output/playwright/kcpq-calendar-month.jpg)。原页面布局及主题问题见 [修改前截图](output/playwright/kcpq-market-overview-en.png)。
- 最终实现为 [大盘截图](output/playwright/kcpq-market-overview-final.jpg)，地址为 `http://127.0.0.1:18888/#/market-overview`。
- [整体并排比较](output/playwright/kcpq-market-comparison.png) 展示改造前后同一大盘入口。[主题局部比较](output/playwright/kcpq-market-theme-comparison.png) 对照既有导航、字体、按钮及深色工作区。
- 桌面 CSS 视口为974×923，浏览器 DPR 为2。截图工具已输出974×923的 CSS 像素图，比较保持1∶1。窄屏为390×844，截图尺寸同为390×844。
- 状态为休市，八个指数的供应商观测时间均为2026-11-13。默认选中上证指数与沪深300，区间为近三个月，基准日期为2026-08-13。

## 比较与修复记录

### 第一轮

- P1，深色页面出现白色卡片，标题对比度不足。改用现有 `qd-workspace-page` 主题变量，并补上页面自身的深色主题计算。最终面板为 `#171717`，字体继承现有 SF Pro Text、Inter 及中文回退字体。
- 八张卡片改为桌面四列、窄屏两列，补入真实日线缩略图。布局变化对应本轮明确要求。
- P1，清空所有选择后重新勾选，会使 Vue 复用主图与图例容器。[问题截图](output/playwright/kcpq-market-overlay-cn.jpg) 保留该状态。已给主图、图例及空状态添加稳定 key，并在图表 DOM 变化时释放旧实例。

### 第二轮

- 清空后重新勾选、中文切换及图例切换通过复测。[修复后截图](output/playwright/kcpq-market-overlay-cn-fixed.jpg) 显示正常双曲线。
- 最终 DOM 回执确认主图有一个 canvas、图例有零个 canvas、缩略图有八个 canvas，主图高度310px。
- 多选第三个指数并切到六个月区间通过。[最终三指数截图](output/playwright/kcpq-market-overlay-final-three.jpg) 展示叠加状态，移除指数后图例与特征同步恢复。
- [浅色主题截图](output/playwright/kcpq-market-overlay-light.jpg) 和 [窄屏截图](output/playwright/kcpq-market-overlay-narrow.jpg) 已核对布局。最终曲线配色通过深浅两种面板的3∶1对比度回归。窄屏 DOM 回执显示正文宽度与视口均为390px。

## 五项视觉核对

- 字体沿用工作区字体族，标题22px、指数点位23px，数值采用等宽数字。名称与操作图标在卡片内对齐。
- 间距采用现有页面内边距、6px圆角、10px卡片间隔。参考表格保留局部横向滚动。
- 颜色取自共享面板、边框及文字变量，价格采用红涨绿跌。八条指数曲线使用固定对应色，浅深面板对比度均至少3∶1。
- 图标及品牌使用已有资源，缩略图和主图均由真实数值绘制。截图清晰，无替代性图片资产。
- 中文与英文标题、来源、休市状态、共同起点、指数特征及参考因子均已显示。页面明确提示供应商延迟与历史版本覆盖。

## 运行验证

- 后端聚焦回归55项通过，覆盖 SQL 日历聚合、行情服务、失效租约禁止写入、认证与 OpenAPI。
- 桌面单元测试728项通过，Agent 契约对齐10项通过。Ruff、聚焦 ESLint、Compose 配置和生产镜像构建通过。
- 六组正常 HTTP 与只读 SQL 日线聚合逐字段相符，涉及 `002436.SZ`、`600519.SH` 的月线、季线、半年线。
- 指标 IDE 的1M、3M、6M均实际渲染本地 K 线，[月线](output/playwright/kcpq-calendar-month.jpg)、[季线](output/playwright/kcpq-calendar-quarter.jpg)、[半年线](output/playwright/kcpq-calendar-half-year.jpg) 留存截图。
- 在线后台任务取得八个指数报价及各260根日线。请求入口读取 SQLite 缓存，有限 Celery 任务执行采集。最终页面控制台错误为零。
- 旧 `/broker-accounts` 入口已验证跳转至大盘页。临时主题、语言和视口测试结束后已恢复深色英文界面及原视口。

## 限制

月、季、半年线展示已完成自然周期。多指数主图采用共同起点涨跌幅，卡片保留原始点位。指数历史属于供应商最新修订版本，完整历史 PIT 尚待积累。交易时段的在线刷新仍需随实际开市持续观察。原真实时钟模拟账户买卖验收继续等待2026-11-16和2026-11-17。
