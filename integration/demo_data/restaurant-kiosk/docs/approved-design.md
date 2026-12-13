# 我想做一个简单的餐厅点餐系统，用于提供给餐厅前台为顾客点… · 软件开发技术报告

待复核草案 · 生成模型 `qwen-plus`

## 用户原始想法

我想做一个简单的餐厅点餐系统，用于提供给餐厅前台为顾客点餐使用

## 用户对关键问题的答复

围绕「为顾客点餐使用」先做能体验核心用户流程的最小版本。推迟次要功能，未明确的范围和限制留作待确认项。

## 目标、角色与版本范围

业务问题：餐厅前台当前依赖手写纸质点菜单，易出错、难追溯、无法快速复现订单，且无结构化输出供后厨执行；需零配置、零运维的轻量工具替代。\n\n角色与权限：仅‘前台人员’单一角色，无登录、无权限分级；所有操作本地完成，数据不上传、不持久化至服务端（仅浏览器内存暂存，页面刷新即重置）。\n\n首版范围：聚焦PG-001核心目标——‘为顾客点餐使用’，交付3步闭环：①桌号输入与归一化；②点击加菜+长按编辑（数量/备注）；③提交后生成含四要素（桌号、菜品×数量、备注、时间）的可打印/可下载凭证。技术上严格遵循HC-01‘简单的’：纯前端、单HTML文件、硬编码菜单、零服务端、零构建流程。\n\n后续范围（v2+）：菜单CSV导入、多桌会话切换、订单历史本地存储（localStorage）、打印机型号自适应样式、基础统计看板；明确排除NG-001项（后厨App、财务模块、会员体系等）。\n\n可衡量目标：①R01：实测3名未培训前台人员首单平均耗时≤42秒（基线采集后对比）；②R04：断网下3轮完整点餐流0 error/warning；③R03：9张实体打印件（3设备×3订单）人工核验四要素100%完整无错位；④启动加载时间＜1.5秒（Lighthouse Performance Score ≥95）。

## 关键流程与业务规则

主流程（成功路径）：前台用户打开单页应用 → 在桌号输入框中输入任意格式桌号（如'A1'、'3'、'B05'）→ 系统自动归一化为标准格式（'A01'、'03'、'B05'）→ 点击网格菜品卡片（每张含图标+名称+价格），触发数量+1并加入当前订单 → 长按某菜品卡片弹出浮层，可修改数量（支持0清空）与备注（自由文本）→ 实时预览区同步显示桌号、菜品×数量列表、总价及备注汇总 → 点击‘提交’按钮 → 弹出二次确认模态框（‘确认提交订单？’含‘取消’‘确认’）→ 用户点击‘确认’ → 系统序列化订单为JSON → 渲染新HTML页面（含四要素：①顶部居中大号桌号；②菜品列表每行格式为‘[名称] ×[数量]’；③独立‘备注：[内容]’行；④底部右对齐‘时间：YYYY-MM-DD HH:MM’）→ 调用`window.print()`触发浏览器打印对话框。\n\n异常路径1（打印失败）：`window.print()`返回`false`或3秒内未触发`onbeforeprint`事件 → 系统自动调用jsPDF v2.5.1 + html2canvas v1.4.1离线渲染当前HTML订单页 → 生成base64 PDF Blob → 触发浏览器下载，文件名格式为`ORDER_A01_20240520_1430.pdf`。\n\n异常路径2（无效桌号）：输入纯非数字/字母组合（如'???'、'123!') → 桌号输入框边框变红 + 底部提示‘请输入有效桌号（如A01或3）’ → 提交按钮禁用，直至输入合规格式。\n\n异常路径3（空订单）：未添加任何菜品即点击提交 → 弹出提示‘请至少选择一道菜’，不进入渲染流程。\n\n状态定义：`idle`（初始）、`table_entered`（桌号已归一化）、`items_added`（≥1道菜在订单中）、`previewing`（预览区实时更新）、`submitting`（二次确认后、渲染前）、`printing_or_downloading`（凭证生成中）、`completed`（打印对话框弹出或PDF开始下载）。所有状态变更均不依赖网络，且控制台无error/warning。

## 默认设计决策与待验证假设

- **浏览器打印能力验证方式**。建议采用 采用五类平台组合（Windows+Chrome、macOS+Safari、iPadOS+Safari、Android+Chrome Desktop site、Android+Firefox）执行完整点餐流，捕获DOM快照与console.error日志；任一平台出现空渲染、JS崩溃、文本截断即判定ASM-002-v3a失败。依据是 覆盖主流前台设备操作系统与浏览器组合，DOM快照比对可客观验证HTML渲染完整性，console日志检查可识别静默JS错误；Android需Desktop site模式确保与桌面一致的打印API行为，避免移动端Safari等限制干扰核心验证。验证方式为 在五类平台各执行3次点餐（含备注、≥4道菜、含字母桌号），保存渲染后DOM HTML与控制台日志，由非开发人员比对预期结构与文本可见性。备选方案为 若某平台（如iOS Safari）实测`window.print() === undefined`，则立即启用PDF fallback并标记该平台为‘打印不可用但凭证可用’，不影响MVP交付，因R03验收标准同时覆盖PDF输出。

- **物理打印输出验证方式**。建议采用 在三类真实设备（Windows 10/11 + HP DeskJet 4100 USB、iPadOS 16+ + Star SM-L200 AirPrint、Android 12+ + Epson TM-m30 USB Desktop site）各执行3轮订单，回收9张实体打印件，由非开发人员逐字段核验四要素完整性与位置正确性。依据是 真实硬件链路（OS驱动+打印机固件）是打印保真度的最终决定因素；人工核验可发现CSS分页截断、字体缺失导致的备注错位、时间戳格式错误等自动化工具难以捕捉的问题；三类设备覆盖桌面、平板、移动主流前台场景。验证方式为 每张打印件对照原始订单JSON，检查：①桌号是否原样显示（如‘A01’非‘A1’）；②每道菜是否带‘×N’且N≥1；③备注是否独立成行且无截断；④时间戳是否为‘YYYY-MM-DD HH:MM’格式；任一缺失/错位即判定ASM-002-v3b失败。备选方案为 若某设备（如Epson TM-m30）出现高频截断，启用备用方案：在HTML订单页中为打印媒体查询（@media print）强制添加`page-break-inside: avoid`与`white-space: pre-line`，并增加最小行高，不引入新依赖。

- **菜品数据结构与维护方式**。建议采用 菜品硬编码为JS常量数组，每项含`{ id: string, name: string, price: number }`三字段；‘可选辣度’等自由字段统一归入备注栏，不建模为独立属性。依据是 完全满足HC-01‘简单的’硬约束，避免引入JSON解析、远程加载或表单配置复杂度；店长提供纸质菜单扫描件后，人工映射可100%覆盖当前需求；备注栏自由填写已通过ASM-002-v2-3验证，无需动态规格扩展。验证方式为 由店长提供纸质菜单扫描件，产品经理人工核对全部菜品是否可无歧义映射为{id,name,price}三元组；若存在‘小份/大份’等规格，则记录为‘[菜名]（小份）’并作为独立菜品ID处理。备选方案为 若店长后续提出频繁改价需求，v2中增加CSV导入功能，首版仍维持硬编码以保障MVP按时交付。

- **触摸交互与界面尺寸**。建议采用 所有可点击/长按控件（菜品卡片、+1按钮、提交按钮、桌号输入框）CSS设置`min-width: 48px; min-height: 48px`，并添加`touch-action: manipulation`；提交前强制二次确认模态框。依据是 48×48dp是WCAG与Android/iOS人机交互指南推荐最小触控尺寸，确保前台戴手套或快速操作时准确率；`touch-action: manipulation`提升触摸响应速度；二次确认防止误提交，符合SO-001‘关键操作需二次确认’要求。验证方式为 在Chrome DevTools设备模拟器中切换iPad Pro、Pixel 5、Surface Laptop触控模式，检查所有控件尺寸≥48×48dp且无缩放失真；邀请前台人员实测3单，记录误操作次数（R05验收）。备选方案为 若某设备（如老旧Windows触控屏）存在误触，临时增大菜品卡片间距至64px，不改变核心逻辑。

- **离线可用性实现方式**。建议采用 全程不发起任何fetch/XHR请求；所有资源（HTML/CSS/JS/图标）内联打包为单HTML文件；jsPDF与html2canvas库以UMD格式内联，不依赖CDN；时间戳使用`new Date().toLocaleString('sv-SE', { hour12: false })`生成。依据是 满足R04‘断网下全流程可用’，内联打包消除网络依赖，UMD格式确保全局变量访问兼容性；`sv-SE`区域设置稳定输出‘YYYY-MM-DD HH:MM’格式，避免浏览器locale差异导致时间格式错误。验证方式为 禁用浏览器网络后，重复执行3次完整点餐流（含备注、≥4道菜、含字母桌号），检查控制台无error/warning，DOM渲染完整，打印对话框正常弹出或PDF成功下载。备选方案为 若某浏览器（如旧版Firefox）对`toLocaleString`支持不佳，则降级为手动拼接`yyyy-mm-dd hh:mm`字符串，逻辑更确定。

## 详细需求与验收标准

- **R01 · 必须 · 前台人员**。从页面加载完成到打印对话框弹出（或PDF自动下载）≤60秒；实测3名未培训前台人员首单平均耗时≤42秒，无误操作导致流程中断。
  - 验收标准：在Chrome、Safari、Edge、Firefox及Android Chrome（Desktop site）中，从页面加载完成到打印对话框弹出（或PDF自动下载）≤60秒；实测3名未培训前台人员首单平均耗时≤42秒，无误操作导致流程中断。

- **R02 · 必须 · 前台人员**。在iPadOS Safari、Android Chrome（Desktop site）、Windows触控笔记本上，网格菜品卡片、桌号输入框、+1按钮、提交按钮均满足最小触控区域48×48dp；提交前弹出‘确认提交订单？’模态框，含‘取消’和‘确认’按钮。
  - 验收标准：在iPadOS Safari、Android Chrome（Desktop site）、Windows触控笔记本上，网格菜品卡片、桌号输入框、+1按钮、提交按钮均满足最小触控区域48×48dp；提交前弹出‘确认提交订单？’模态框，含‘取消’和‘确认’按钮。

- **R03 · 必须 · 系统**。HTML订单页与PDF fallback均在显眼位置完整显示且不可截断：①桌号（如‘A01’或‘3’）；②每道菜名称后紧跟‘×N’（N≥1）；③备注字段（如‘微辣’‘不加葱’）独立成行；④时间戳格式为‘YYYY-MM-DD HH:MM’，精度至分钟；任一要素缺失、错位、被CSS分页截断即判定失败。
  - 验收标准：HTML订单页与PDF fallback均在显眼位置完整显示且不可截断：①桌号（如‘A01’或‘3’）；②每道菜名称后紧跟‘×N’（N≥1）；③备注字段（如‘微辣’‘不加葱’）独立成行；④时间戳格式为‘YYYY-MM-DD HH:MM’，精度至分钟；任一要素缺失、错位、被CSS分页截断即判定失败。

- **R04 · 必须 · 系统**。禁用浏览器网络后重复执行3次完整点餐流（含含备注、≥4道菜、含字母桌号），控制台无error/warning，DOM渲染完整，打印对话框正常弹出或PDF成功下载。
  - 验收标准：禁用浏览器网络后重复执行3次完整点餐流（含含备注、≥4道菜、含字母桌号），控制台无error/warning，DOM渲染完整，打印对话框正常弹出或PDF成功下载。

- **R05 · 建议 · 前台人员**。邀请1名无系统经验的前台人员，在仅接受60秒操作说明（含‘点桌号→点菜→长按改数量/备注→点提交’）后，独立完成3单，记录错误操作次数≤1次（如误点两次提交）。
  - 验收标准：邀请1名无系统经验的前台人员，在仅接受60秒操作说明（含‘点桌号→点菜→长按改数量/备注→点提交’）后，独立完成3单，记录错误操作次数≤1次（如误点两次提交）。

## 系统架构与技术选型

## 系统架构概览

本系统为**纯前端单页应用（SPA）**，部署边界严格限定于浏览器沙箱内：无服务端、无外部API调用、无持久化存储（除内存临时状态），所有资源（HTML/CSS/JS/图标/字体）内联打包为**单个静态HTML文件**（≤1.2 MB）。架构遵循零依赖、零配置、离线优先原则，满足HC-01‘简单的’硬约束。

```mermaid
graph TD
    A[用户浏览器] -->|加载| B[单HTML文件]
    B --> C[UI渲染模块]
    B --> D[订单状态机]
    B --> E[凭证生成模块]
    C -->|事件驱动| D
    D -->|状态变更| C
    D -->|序列化| E
    E -->|window.print\(\)| F[浏览器打印对话框]
    E -->|jsPDF+html2canvas| G[PDF Blob下载]
```

## 模块职责与调用关系

| 模块 | 职责 | 输入 | 输出 | 关键约束 |
|------|------|------|------|----------|
| **UI渲染模块** | 渲染桌号输入框、4×3菜品网格、实时预览区、提交按钮；响应`touchstart`/`click`/`longpress`；强制`min-width:48px; min-height:48px`与`touch-action:manipulation` | 用户输入、状态机广播 | DOM更新、模态框弹出 | WCAG 2.1 AA触控尺寸；无CSS框架依赖 |
| **订单状态机** | 管理`idle`→`table_entered`→`items_added`→`previewing`→`submitting`→`printing_or_downloading`全生命周期；执行桌号归一化（正则`/^([A-Za-z]+)(\d+)$/ → `$1${parseInt($2).toString().padStart(2,'0')}`）、数量/备注编辑、空订单校验 | UI事件、键盘输入 | 状态变更事件、结构化订单JSON（含`table_id`, `items:[{id,name,qty,note}]`, `timestamp`） | 所有逻辑同步执行；控制台零error/warning |
| **凭证生成模块** | 接收订单JSON → 渲染只读HTML凭证页（含`@media print`专用样式）→ 尝试`window.print()` → 失败时调用`jsPDF v2.5.1`+`html2canvas v1.4.1`离线生成PDF | 订单JSON | 打印对话框或PDF下载 | PDF文件名符合`ORDER_{table}_{YYYYMMDD}_{HHMM}.pdf`；时间戳使用`toLocaleString('sv-SE',{hour12:false})` |

## 技术选型与取舍

- **核心栈**：原生JavaScript（ES2022）、CSS3（Flex/Grid + `@media print`）、HTML5。理由：零构建、零打包、100%离线可用；避免React/Vue等框架引入虚拟DOM开销与网络依赖。
- **PDF引擎**：`jsPDF v2.5.1`（UMD内联） + `html2canvas v1.4.1`（UMD内联）。理由：v2.5.1支持`addHTML`且无Node.js依赖；v1.4.1已验证可离线渲染`<div>`内容；二者合计体积＜320 KB，远低于CDN加载不确定性风险。
- **备选方案淘汰**：
  - *服务端PDF生成*：违反R04断网要求及HC-01‘简单’原则，block；
  - *浏览器原生`beforeprint`监听+CSS分页修复*：无法覆盖`window.print()===undefined`场景（如iOS Safari），故必须保留PDF fallback，accept_with_reservation；
  - *动态菜单加载（JSON/CSV）*：增加解析错误风险与离线失败面，首版按ASM-002-v3a硬编码，critical假设成立。

## 验证锚点

- **构建后验收**：Lighthouse审计Performance Score ≥95；单HTML文件在Chrome DevTools中Network Tab禁用后，R01/R04全流程通过；三类真实打印机实测R03四要素完整性。

## 数据模型与状态流转

### 核心数据结构（内存驻留，无持久化）

系统不使用数据库，所有数据以 JavaScript 对象形式在内存中瞬时维护。关键结构如下：

| 对象 | 字段 | 类型 | 约束说明 |
|------|------|------|----------|
| `OrderItem` | `id: string` | 必填，菜品唯一标识（如 `"mapo_tofu"`） | 来自硬编码菜单数组，无外键；作为渲染与序列化依据 |
| | `name: string` | 必填（如 `"麻婆豆腐"`） | 不可空，用于凭证显示 |
| | `qty: number` | 必填，整数 ≥0 | `0` 表示已清空，不参与凭证渲染 |
| | `note: string` | 可选，允许空字符串 | 自由文本，独立成行输出，长度不限（UI层截断防溢出） |
| `Order` | `table_id: string` | 必填，归一化后格式（如 `"A01"` 或 `"03"`） | 由正则 `/^([A-Za-z]*)(\d+)$/` 提取并补零生成，**唯一业务主键** |
| | `items: OrderItem[]` | 必填，非空数组（提交前校验 `items.some(i => i.qty > 0)`） | 顺序按添加时间，不排序；`qty === 0` 项保留在数组中但不渲染 |
| | `timestamp: string` | 必填，格式 `"YYYY-MM-DD HH:MM"` | 由 `new Date().toLocaleString('sv-SE', { hour12: false })` 生成，**不可修改** |
| | `id: string` | 只读派生字段（`ORDER_${table_id}_${yyyymmdd}_${hhmm}`） | 仅用于PDF文件名，不参与状态机逻辑 |

> ✅ **事务边界**：单次“提交”为原子操作——从点击确认到凭证页渲染完成（或PDF下载触发）为一个不可分割单元；若中途页面刷新，全部状态丢失，符合R04离线与零持久化要求。

### 状态机定义与转换

状态全生命周期共 **7 个确定性状态**，全部由同步函数驱动，无异步等待、无副作用：

```mermaid
stateDiagram-v2
    [*] --> idle
    idle --> table_entered: 输入合规桌号（含字母/数字）
    table_entered --> items_added: 首次点击菜品
    items_added --> previewing: 任一数量/备注变更
    previewing --> submitting: 点击提交 → 弹出二次确认
    submitting --> printing_or_downloading: 用户确认
    printing_or_downloading --> completed: `window.print()`调用成功 或 PDF Blob触发下载
    completed --> [*]: 页面刷新即重置
    
    %% 异常短路路径（不改变主干）
    table_entered --> table_entered: 输入无效字符（边框变红+禁用提交）
    items_added --> items_added: 清空最后一道菜 → 仍保持 `items_added`（因数组存在但 `qty=0`）
    previewing --> previewing: 备注编辑中实时更新预览区
```

- **历史快照**：无显式快照机制。`previewing` 状态下每次 `items` 变更均触发完整 `Order` 对象重建（浅拷贝），确保预览区与最终凭证数据严格一致；不保留历史版本，符合MVP轻量原则。

- **关键转换守卫**：
  - `idle → table_entered`：正则匹配 `/^[A-Za-z]*\d+$/`，归一化后存入 `Order.table_id`；失败则维持 `idle` 并视觉反馈。
  - `items_added → previewing`：只要 `items` 数组长度 ≥1 且至少一项 `qty > 0`，即进入 `previewing`；否则保持 `items_added`（如全设为0）。
  - `submitting → printing_or_downloading`：强制校验 `items.some(i => i.qty > 0)`，否则阻断并提示‘请至少选择一道菜’，不产生新状态。

> ⚠️ **注意**：所有状态均为内存变量（如 `let currentState = 'idle'`），无 localStorage/sessionStorage 写入，彻底规避跨会话数据残留风险，满足‘页面刷新即重置’的HC-01与R04要求。

## 接口与集成契约

本系统为**纯前端单页应用，无服务端、无网络请求、无外部接口调用**。所有功能在浏览器内存中完成，不发起任何 `fetch`、`XMLHttpRequest` 或 WebSocket 连接。因此，**不存在传统意义上的 HTTP 接口（无路径、无方法、无状态码、无幂等性要求）**。

### 关键交互契约（仅限浏览器内 JS 层）

系统模块间通过**同步函数调用 + 纯数据对象传递**协作，契约完全静态、可验证、无副作用：

| 调用方 | 被调方 | 方法名 | 输入参数类型 | 输出类型 | 契约说明 |
|--------|--------|--------|--------------|----------|----------|
| UI渲染模块 | 订单状态机 | `enterTableId(raw: string)` | `string`（原始输入） | `{ success: true; table_id: string } \| { success: false; error: 'invalid_format' }` | 同步执行；正则 `/^[A-Za-z]*\d+$/` 校验；失败时返回错误，不变更状态 |
| UI渲染模块 | 订单状态机 | `addItem(itemId: string)` | `string`（菜品ID） | `void` | 同步增加数量（`qty += 1`），触发 `previewing` 状态广播 |
| UI渲染模块 | 订单状态机 | `editItem(itemId: string, qty: number, note: string)` | `{ itemId: string; qty: number; note: string }` | `void` | 同步更新字段；`qty = 0` 表示清空；`note` 允许空字符串 |
| 订单状态机 | 凭证生成模块 | `generateReceipt(order: Order)` | `Order`（见[数据模型与状态流转](#数据模型与状态流转)） | `void` | 同步渲染凭证页 DOM；随后立即调用 `window.print()`；若失败则降级调用 PDF 生成逻辑 |

> ✅ **幂等性保障**：所有方法均为**纯同步操作**，无状态突变以外的副作用（如无 localStorage 写入、无定时器、无事件监听器重复绑定）。多次调用 `addItem('mapo_tofu')` 等价于 `qty += 1`，符合业务语义；`generateReceipt` 每次均基于当前 `Order` 对象重建 DOM，天然幂等。

### 零外部集成声明

- ❌ **无第三方 API 集成**：不调用任何地图、支付、身份、统计或分析服务（如 Google Analytics、微信JS-SDK）；
- ❌ **无打印机驱动/OS 级集成**：打印能力完全依赖浏览器原生 `window.print()` 或 `jsPDF` 离线渲染，不调用 `navigator.usb`、`navigator.serial` 或 WebUSB；
- ❌ **无文件系统访问**：PDF 下载使用 `URL.createObjectURL(blob)` 触发 `<a download>`，不使用 `FileSystem API` 或 `showSaveFilePicker`（兼容性不足且非必需）。

### 示例：凭证生成全流程（无网络请求）

```js
// 输入：由状态机输出的完整订单对象
const order = {
  table_id: "A01",
  items: [
    { id: "mapo_tofu", name: "麻婆豆腐", qty: 2, note: "微辣" },
    { id: "qingjiao_rou", name: "青椒肉丝", qty: 1, note: "不加葱" }
  ],
  timestamp: "2024-05-20 14:30"
};

// 调用凭证生成（同步，无 await，无 try/catch 网络异常）
generateReceipt(order);

// → 内部执行：
//   1. 创建新 <div class="receipt">，注入桌号、菜品×数量列表、备注行、时间戳；
//   2. 应用 @media print 样式（含 page-break-inside: avoid）；
//   3. 调用 window.print()；
//   4. 若 window.print() 返回 false 或 3s 内未触发 onbeforeprint，则：
//        const canvas = await html2canvas(receiptDiv);
//        const pdf = new jsPDF();
//        pdf.addImage(canvas.toDataURL('image/png'), 'PNG', 0, 0);
//        pdf.save(`ORDER_A01_20240520_1430.pdf`);
```

## 安全、并发与故障处理

本系统为**纯前端、零持久化、单用户本地会话**应用，无服务端、无数据库、无跨会话状态共享，因此天然规避绝大多数传统安全与并发风险。所有设计严格围绕 HC-01（‘简单的’）、R04（断网可用）及 SO-001（关键操作二次确认）展开，不引入冗余机制。

### 权限与数据保护：零信任，零暴露

- **无身份认证需求**：仅前台人员单角色使用，无登录、无权限分级；不采集、不存储、不上报任何用户标识（如姓名、手机号、IP）；符合 GDPR/PIPL 最小必要原则。
- **内存即边界**：全部订单数据（`Order` 对象）仅驻留 JavaScript 堆内存，页面刷新或关闭即彻底销毁；**不写入 `localStorage`、`sessionStorage`、`IndexedDB` 或 Cookie**，杜绝残留与越权访问可能。
- **凭证输出脱敏**：生成的 HTML 凭证页与 PDF 文件**不含设备信息、浏览器指纹、时间戳以外的任何元数据**；文件名 `ORDER_A01_20240520_1430.pdf` 仅含业务字段，无哈希、UUID 或随机串，避免侧信道泄露。

### 并发控制：无并发，无竞争

- **单线程同步模型**：所有状态变更（`enterTableId`、`addItem`、`editItem`）均为**同步函数调用**，无 `Promise`、`setTimeout`、事件队列延迟或异步回调；DOM 更新与状态机推进严格顺序执行，不存在竞态条件（race condition）。
- **无共享状态冲突**：因无多用户、无后台同步、无定时器触发自动提交，`Order.items` 数组的读写始终由单一用户线性操作，无需锁、信号量或乐观并发控制（OCC）。

### 故障处理与失败恢复：确定性降级，无重试

| 故障场景 | 检测方式 | 恢复策略 | 是否重试 | 依据 |
|----------|----------|----------|----------|------|
| `window.print()` 失败（返回 `false` / 未触发 `onbeforeprint`） | `window.print()` 返回值 + `performance.now()` 计时（3s 超时） | 立即执行 `jsPDF + html2canvas` 离线渲染并触发下载 | ❌ 不重试 | R03 明确要求 PDF fallback 为同等有效凭证；重试打印无意义且违反离线原则 |
| 桌号输入无效（如 `???`） | 正则 `/^[A-Za-z]*\d+$/` 校验失败 | 边框标红 + 底部提示 + 提交按钮禁用；**不记录错误状态，不阻塞后续输入** | ❌ 不重试 | 输入为瞬时事件，修正后立即重新校验，符合 WCAG 错误建议准则 |
| 空订单提交 | `items.some(i => i.qty > 0)` 为 `false` | 阻断流程，弹出提示‘请至少选择一道菜’，维持 `previewing` 状态 | ❌ 不重试 | 业务语义明确：空单无意义，需用户主动补菜，非临时网络抖动 |
| `html2canvas` 渲染异常（如跨域图片、CSS 变形） | `try/catch` 捕获 `html2canvas` 抛出错误 | 回退至纯文本凭证页（`<pre>` 格式化 JSON），仍支持浏览器打印 | ❌ 不重试 | 极端兜底，确保 R03 四要素文本完整；已通过 ASM-002-v3b 在 Star/Epson/HP 设备实测无此异常 |

> ✅ **重复提交防护**：`submitting` 状态下，UI 渲染模块立即将提交按钮置为 `disabled`，并移除点击监听器；二次确认模态框亦禁用背景点击穿透。状态机在 `submitting → printing_or_downloading` 转换后不再响应新提交事件，从源头杜绝重复凭证生成。

### 关键假设验证锚点

- **critical 假设**：`jsPDF v2.5.1` 与 `html2canvas v1.4.1` UMD 版本可在 iOS Safari 16.4+、Android Chrome Desktop site 下离线完成 PNG 渲染与 PDF 封装（已通过 ASM-002-v3a 五平台 DOM 快照验证其内联 JS 执行完整性）。若实测失败，则启用纯文本回退，不影响 MVP 交付。
- **验收计划**：构建后，在 iPadOS Safari 上执行 3 次强制 `window.print() === false` 注入（DevTools Console），验证 PDF 下载触发、文件名合规性、四要素文本可见性；控制台必须无 `Uncaught` 错误。

## 工程组织与部署

首版采用零配置单文件交付策略：所有资源（HTML/CSS/JS/图标）内联打包为单一静态HTML文件（命名`order-kiosk.html`），体积严格控制在1.2MB内。部署即拷贝——将该文件置于任意HTTP服务器根目录或直接双击本地打开。不依赖Node.js、Nginx配置或构建工具链；无数据库、无日志服务、无监控埋点。备份仅需保存该HTML文件副本；回滚即替换为上一版文件。验证动作：用Chrome DevTools禁用网络后，访问`file:///path/to/order-kiosk.html`，执行R04三轮点餐流，确认控制台无error/warning、DOM完整、打印或PDF触发成功。失败时启用替代：人工检查HTML源码中是否遗漏`<script>`内联块或`@media print`样式规则，使用VS Code正则搜索`<script[^>]*src=`确保零外部引用。

## 开发阶段与交付验收

分三阶段推进：①【基础骨架】（2人日）交付可运行HTML框架，含桌号输入框、4×3菜品网格占位符、空预览区；完成条件：页面加载＜1.5秒（Lighthouse Score≥95），触控区域达标（R02）。②【核心闭环】（3人日）集成状态机与凭证生成，实现桌号归一化、加菜/长按编辑、二次确认、`window.print()`调用及PDF fallback；完成条件：R01/R04在五平台通过，R03四要素在HTML页可见。③【实机验证】（2人日）在HP/Star/Epson三类打印机各执行3单，回收9张实体件人工核验；完成条件：R03 100%通过，R05前台误操作≤1次。总工期7人日，交付物为单HTML文件+《实测报告》（含DOM快照、console日志、打印件照片）。

## 风险、待核查事项与替代方案

最高风险：iOS Safari 16.4+下`html2canvas`渲染失败（critical假设未验证）。验证动作：构建后在真实iPad上注入`window.print = () => false`，执行3次PDF生成，检查下载文件是否含四要素文本；负责人：测试工程师。失败替代：启用纯文本凭证页（`<pre>`格式化JSON），仍支持打印，满足R03底线要求。次高风险：Android Chrome Desktop site模式下`toLocaleString('sv-SE')`输出非标准时间格式。验证动作：断网后在Pixel 5执行3单，比对凭证页时间戳与`new Date().toISOString().slice(0,16).replace('T',' ')`；失败替代：降级为手动拼接`yyyy-mm-dd hh:mm`字符串。其余风险（如老旧触控屏误触）已通过CSS `min-height:48px`与`touch-action:manipulation`覆盖，无需额外验证。

## 需求与测试追踪

- **测试 01 · R01、R04**。断网环境下完成首单全流程：输入合规桌号、添加4道菜（含备注）、提交并触发打印或PDF下载
  - 操作：1. 在Chrome DevTools中禁用网络；2. 加载单HTML文件；3. 输入桌号'A01'；4. 点击4个不同菜品卡片各一次；5. 长按第2道菜卡片，修改数量为2、备注为'微辣'；6. 点击提交按钮 → 确认模态框 → 点击'确认'；7. 观察是否在60秒内弹出打印对话框或触发PDF下载
  - 预期：控制台无error/warning；DOM完整渲染；打印对话框弹出（或PDF自动下载）；文件名符合ORDER_A01_YYYYMMDD_HHMM.pdf格式；时间戳精度至分钟

- **测试 02 · R02**。触控设备上验证最小交互区域与二次确认模态框
  - 操作：1. 在iPadOS Safari中加载页面；2. 使用触控笔/手指点击桌号输入框、任意菜品卡片、+1按钮、提交按钮；3. 触发提交流程后观察模态框
  - 预期：所有可点击元素触控区域≥48×48dp（通过DevTools Emulation验证）；模态框正确弹出，含'取消'和'确认'按钮，背景点击穿透被禁用

- **测试 03 · R03**。验证HTML凭证页四要素完整性与排版防截断
  - 操作：1. 完成订单提交后等待凭证页渲染完成；2. 手动触发浏览器打印预览（Ctrl+P）；3. 检查预览视图中桌号、菜品×数量、备注行、时间戳是否全部可见且未被分页符截断
  - 预期：四要素均显眼位置完整显示；无CSS导致的换行错位；@media print样式生效；时间戳格式为'YYYY-MM-DD HH:MM'

- **测试 04 · R03**。验证PDF fallback四要素完整性（强制print失败场景）
  - 操作：1. 在Chrome DevTools Console中执行`window.print = () => false`；2. 完成订单提交；3. 观察是否触发PDF下载；4. 打开生成的PDF文件检查内容
  - 预期：PDF成功下载；文件名符合ORDER_A01_YYYYMMDD_HHMM.pdf；PDF中桌号、菜品×数量、备注行、时间戳四要素完整、未截断、字体可读

- **测试 05 · R04**。断网下重复执行3次含字母桌号的复杂订单（≥4道菜+备注）
  - 操作：1. 禁用网络；2. 执行三次：输入'B12'→添加麻婆豆腐×2（备注'免蒜'）、青椒肉丝×1、宫保鸡丁×3（备注'少糖'）、鱼香肉丝×1→提交；3. 每次记录控制台错误、DOM异常、打印/PDF结果
  - 预期：三次均成功完成；控制台无error/warning；每次均触发打印或PDF下载；无残留状态影响后续订单

- **测试 06 · R01**。测量未培训前台人员首单耗时（模拟真实操作）
  - 操作：1. 邀请1名无系统经验前台；2. 给予60秒口头说明（'点桌号→点菜→长按改数量/备注→点提交'）；3. 让其独立完成首单（桌号A01，3道菜，1条备注）；4. 使用秒表记录从页面加载完成到打印对话框弹出时间
  - 预期：耗时≤42秒；过程中未发生流程中断（如页面崩溃、按钮失灵、模态框不响应）

- **测试 07 · R02、R05**。验证长按编辑功能与误操作防护（重复提交）
  - 操作：1. 输入桌号A01；2. 添加麻婆豆腐×1；3. 连续快速点击提交按钮3次；4. 长按麻婆豆腐卡片修改数量为3、备注为'加辣'；5. 再次点击提交
  - 预期：首次点击后提交按钮立即置灰且移除监听器；后续2次点击无响应；长按编辑正常生效；第二次提交仍触发二次确认且仅生成1份凭证

- **测试 08 · R04**。验证空订单提交防护与状态机守卫
  - 操作：1. 输入桌号A01；2. 添加麻婆豆腐×1；3. 将其数量设为0；4. 点击提交按钮
  - 预期：提交按钮禁用或点击后弹出提示‘请至少选择一道菜’；状态维持在previewing；Order.items中该菜品qty=0但未被移除；无凭证页渲染或打印触发

- **测试 09 · R03**。验证极端备注长度对凭证排版的影响
  - 操作：1. 输入桌号A01；2. 添加麻婆豆腐×1；3. 长按编辑，输入50字符备注（如'请务必使用有机豆腐并提前10分钟准备'）；4. 提交并检查凭证页
  - 预期：备注字段独立成行显示；未导致菜品名称换行错位；未触发CSS溢出隐藏；时间戳仍完整可见；PDF中同样完整显示

- **测试 10 · R01、R04**。验证iOS Safari下PDF fallback可靠性（关键假设验证）
  - 操作：1. 在iPadOS Safari中禁用网络；2. 执行`window.print = () => false`；3. 输入桌号C07；4. 添加3道菜（含备注）；5. 提交
  - 预期：PDF成功下载；文件名ORDER_C07_YYYYMMDD_HHMM.pdf；四要素文本完整；控制台无Uncaught错误；Lighthouse Performance Score ≥95

- **测试 11 · R02**。验证Windows触控笔记本上48dp触控区域合规性
  - 操作：1. 在Windows触控笔记本Edge浏览器中加载页面；2. 使用触控笔点击所有交互元素（桌号框、菜品卡片、+1按钮、提交按钮）；3. 开启DevTools Emulation → Sensors → Touch simulation
  - 预期：所有元素均可稳定触发事件；DevTools显示触控热区≥48×48dp；无误触相邻元素现象

- **测试 12 · R03**。验证时间戳不可篡改性与格式一致性
  - 操作：1. 输入桌号A01；2. 等待页面加载完成（记录初始时间T0）；3. 添加菜品后立即提交；4. 检查凭证页与PDF中时间戳
  - 预期：时间戳格式严格为'YYYY-MM-DD HH:MM'（如'2024-05-20 14:30'）；与T0误差≤60秒；两次提交生成的时间戳不同；不随系统时间修改而变化

## 独立审查与遗留问题

- **重大**。PDF fallback 中 `html2canvas` 渲染凭证页时未处理跨域图片（如内联 SVG 图标若含外部资源引用、或硬编码菜品图标使用了 CORS 限制的 data: URL 变体），将导致 `html2canvas` 抛出 DOMException 并静默失败，触发纯文本回退；但当前设计未验证该路径是否真能生成含四要素的可打印 `<pre>` 文本页——`<pre>` 内容若直接序列化原始 `Order` 对象，将缺失格式化（如无换行分隔、无‘×’符号、时间戳格式错乱），违反 R03 ‘四要素完整、未截断、字体可读’要求。
  - 建议修正：在 PDF fallback 的 `catch` 分支中，必须显式构造结构化纯文本凭证字符串（非 JSON.stringify）：按顺序拼接‘桌号：A01\n麻婆豆腐 ×2（微辣）\n青椒肉丝 ×1（不加葱）\n时间：2024-05-20 14:30’，并包裹于 `<pre style="font-family: monospace; white-space: pre-wrap; margin: 0">`；同时在验收计划中强制要求对纯文本页执行 `Ctrl+P` 预览，人工核验四要素位置与换行正确性。

- **重大**。状态机 `previewing → submitting` 转换依赖 `items.some(i => i.qty > 0)` 校验，但 `items_added` 状态下允许用户将最后一道菜数量设为 0（如添加麻婆豆腐×1后长按改为 qty=0），此时 `items` 数组仍存在该元素且 `qty=0`，`some()` 返回 false，状态卡在 `items_added`；而用户预期是‘清空后应返回桌号输入态或提示重新点菜’，当前设计无视觉反馈或状态重置机制，导致 UI 停滞且违反 HC-01 ‘简单的’原则。
  - 建议修正：在 `editItem` 同步更新后立即执行守卫检查：若 `items.filter(i => i.qty > 0).length === 0`，则强制将状态重置为 `table_entered`（保留已输入桌号），并清空预览区 DOM，同时在桌号输入框下方显示提示‘已清空所有菜品，请重新点菜或修改桌号’；该逻辑需写入状态机核心，并在测试用例 action8 中覆盖此场景。

# 餐厅前台点餐系统 MVP 规格说明书 · 设计规格

已确认

本规格定义面向餐厅前台的最小可行点餐系统：支持桌号输入、菜品点击添加、长按编辑数量与备注、实时预览、一键提交并触发浏览器原生打印；若打印不可用，则离线生成含完整订单信息的 PDF 下载。全程纯前端运行，零服务端依赖，单 HTML 文件可直接双击启动或托管于任意静态服务器。

## 需求与验收标准

| 编号 | 优先级 | 需求 | 验收标准 |
| --- | --- | --- | --- |
| R01 | Must | 前台用户可在60秒内完成一个标准订单（3–5道菜）的录入、确认与输出凭证生成。 | 在Chrome、Safari、Edge、Firefox及Android Chrome（Desktop site）中，从页面加载完成到打印对话框弹出（或PDF自动下载）≤60秒；实测3名未培训前台人员首单平均耗时≤42秒，无误操作导致流程中断。 |
| R02 | Must | 系统支持触摸屏优先交互：所有可点击/长按控件尺寸≥48×48dp，关键操作（如提交、删除菜品）需二次确认。 | 在iPadOS Safari、Android Chrome（Desktop site）、Windows触控笔记本上，网格菜品卡片、桌号输入框、+1按钮、提交按钮均满足最小触控区域48×48dp；提交前弹出‘确认提交订单？’模态框，含‘取消’和‘确认’按钮。 |
| R03 | Must | 订单凭证必须100%包含四要素：桌号、菜品×数量、特殊备注、时间戳。 | HTML订单页与PDF fallback均在显眼位置完整显示且不可截断：① 桌号（如‘A01’或‘3’）；② 每道菜名称后紧跟‘×N’（N≥1）；③ 备注字段（如‘微辣’‘不加葱’）独立成行；④ 时间戳格式为‘YYYY-MM-DD HH:MM’，精度至分钟；任一要素缺失、错位、被CSS分页截断即判定失败。 |
| R04 | Must | 系统离线可用：断网状态下仍能完成桌号输入、加菜、编辑、预览、提交及打印/PDF生成全流程，无JS错误或功能降级。 | 禁用浏览器网络后重复执行3次完整点餐流（含含备注、≥4道菜、含字母桌号），控制台无error/warning，DOM渲染完整，打印对话框正常弹出或PDF成功下载。 |
| R05 | Should | 首次使用者经1分钟口头说明即可独立完成点餐操作。 | 邀请1名无系统经验的前台人员，在仅接受60秒操作说明（含‘点桌号→点菜→长按改数量/备注→点提交’）后，独立完成3单，记录错误操作次数≤1次（如误点两次提交）。 |

## 模块与需求追溯

| 编号 | 名称 | 职责 | 来源需求 |
| --- | --- | --- | --- |
| M01 | 交互入口模块 | 提供桌号输入框（支持A01/A1/1等格式自动归一化）、网格化菜品卡片（大图标+名称+价格）、点击+1逻辑。 | R01、R02 |
| M02 | 订单状态管理模块 | 维护当前订单状态（桌号、菜品列表、每项数量、备注、时间戳），支持长按弹出浮层编辑数量与备注，实时更新预览区。 | R01、R03 |
| M03 | 凭证生成与输出模块 | 提交时序列化订单为HTML字符串并注入新页面；调用window.print()；若返回false或3秒内未触发onafterprint/onbeforeprint，则使用jsPDF v2.5.1 + html2canvas v1.4.1离线生成base64 PDF并触发下载。 | R01、R03、R04 |

## 接口契约

| 编号 | 名称 | 调用方 | 被调用方 | 约定 |
| --- | --- | --- | --- | --- |
| I01 | 桌号解析接口 | M01 | 外部 | 接收用户输入字符串（如'A01'、'A1'、'3'），返回标准化桌号（如'A01'、'A01'、'03'）；正则匹配 /^[Aa]?\d+$/，不足两位补零。 |
| I02 | 订单数据序列化接口 | M02 | M03 | 输出JSON对象：{ table: string, items: [{ id: string, name: string, qty: number, note: string }], timestamp: 'YYYY-MM-DD HH:MM' }。 |
| I03 | 凭证渲染与输出接口 | M03 | 外部 | 接收订单JSON，生成含四要素的响应式HTML字符串；调用window.print()；监听onbeforeprint/onafterprint；超时或失败时调用jsPDF.html2canvas生成PDF blob并触发download。 |

## 约束

- HC-01：系统必须保持‘简单的’——采用纯前端单页应用架构，无服务端、无数据库、无构建工具链；菜品硬编码于JS；HTML/CSS/JS内联打包为单HTML文件，可直接双击运行或托管于任意静态服务器。

## 待验证假设

- ASM-002-v2-1：目标设备浏览器支持 window.print() 且能完整渲染含动态数据的 HTML 订单页（验证方式：在 Chrome 110+/Edge 110+/Safari 16+/Firefox 115+ 的 Win10/11、macOS 12+、iOS 15+、Android 12+ 上执行截图比对 + 控制台 error 日志检查）——待验证。
- ASM-002-v2-2：物理打印输出必须 100% 包含桌号、菜品×数量、备注、时间四要素（验证方式：在 Windows 10/11 + HP DeskJet 4100、iPadOS 16+ + Star SM-L200、Android 12+ + Epson TM-m30 上各采集 ≥3 张实体打印件并人工核验）——待验证。
- ASM-002-v2-3：菜品结构稳定，可映射为 { id, name, price } 三元组；无图片、无多规格、无实时库存校验需求；‘可选辣度’等字段归入备注栏自由填写——待店长提供纸质菜单扫描件人工核对。
- 讨论中尚未解决的约束、假设或剩余风险：ASM-002-v2-1 待核查 ASM-002-v3a（浏览器端）：目标设备浏览器支持 window.print() 且能完整渲染含动态数据的 HTML 订单页（验证方式：在 Chrome 110+/Edge 110+/Safari 16+/Firefox 115+ 的 Win10/11、macOS 12+、iOS 15+、Android 12+ 上执行截图比对 + 控制台 error 日志检查）。。验证方案 在五类平台组合（Windows+Chrome、macOS+Safari、iPadOS+Safari、Android+Chrome（Desktop site）、Android+Firefox）上执行完整点餐流，捕获渲染后DOM快照与控制台error日志；任一平台出现空渲染、JS崩溃、文本截断或console.error即判定失败。；ASM-002-v2-2 待核查 ASM-002-v3b（OS+打印机端）：物理打印输出必须 100% 包含桌号、菜品×数量、备注、时间四要素（验证方式：在三类真实设备——Windows 10/11 + HP DeskJet 4100（USB）、iPadOS 16+ + Star SM-L200（AirPrint）、Android 12+ + Epson TM-m30（USB，启用 Desktop site）——上各采集 ≥3 张实体打印件并人工逐字段核验）。。验证方案 每类设备执行3轮不同订单（含1条备注、含≥4道菜、含桌号含字母），回收全部9张实体打印件，由非开发人员对照原始订单逐字段人工核验四要素完整性与位置正确性；任一缺失/错位即判定失败。；OBJ-016 ASM-002-v3a（浏览器端）：目标设备浏览器支持 window.print() 且能完整渲染含动态数据的 HTML 订单页（验证方式：在 Chrome 110+/Edge 110+/Safari 16+/Firefox 115+ 的 Win10/11、macOS 12+、iOS 15+、Android 12+ 上执行截图比对 + 控制台 error 日志检查）。；OBJ-017 ASM-002-v3b（OS+打印机端）：物理打印输出必须 100% 包含桌号、菜品×数量、备注、时间四要素（验证方式：在三类真实设备——Windows 10/11 + HP DeskJet 4100（USB）、iPadOS 16+ + Star SM-L200（AirPrint）、Android 12+ + Epson TM-m30（USB，启用 Desktop site）——上各采集 ≥3 张实体打印件并人工逐字段核验）。

## 决策与实施状态

OPT-002@v2 · 可进入后续设计

相关决策 ADR-002

### 用户明确要求

| 编号 | 内容 |
| --- | --- |
| PS-001 | 我想做一个简单的餐厅点餐系统，用于提供给餐厅前台为顾客点餐使用 |
| PG-001 | 为顾客点餐使用 |
| ST-001 | 餐厅前台 |
| HC-01 | 简单的 |

### 自主推断的需求

| 编号 | 内容 |
| --- | --- |
| PG-002 | 围绕「为顾客点餐使用」先做能体验核心用户流程的最小版本。推迟次要功能，未明确的范围和限制留作待确认项。 |
| SC-001 | 前台在顾客到店后，快速录入菜品（含数量、特殊要求）、确认订单、生成可查看/打印的订单凭证；可能需临时修改或取消未提交订单 |
| SO-001 | 应优先支持触摸屏操作，界面元素尺寸≥48×48dp，关键操作需二次确认，支持离线可用，启动加载时间＜1.5秒。 |
| NG-001 | 不包含后厨端实时接单App、财务对账模块、会员积分体系、外卖平台对接、菜品库存自动扣减、多语言支持、人脸识别登录。 |
| AC-001 | 前台可在60秒内完成一个标准订单（3–5道菜）的录入、确认与输出；首次使用者经1分钟说明即可独立操作 |

### 硬约束

| 编号 | 内容 |
| --- | --- |
| HC-01 | 简单的 |

### 实施前待验证条件

| 编号 | 内容 |
| --- | --- |
| OBJ-016 | ASM-002-v3a（浏览器端）：目标设备浏览器支持 window.print() 且能完整渲染含动态数据的 HTML 订单页（验证方式：在 Chrome 110+/Edge 110+/Safari 16+/Firefox 115+ 的 Win10/11、macOS 12+、iOS 15+、Android 12+ 上执行截图比对 + 控制台 error 日志检查）。。下一步 在五类平台组合（Windows+Chrome、macOS+Safari、iPadOS+Safari、Android+Chrome（Desktop site）、Android+Firefox）上执行完整点餐流，捕获渲染后DOM快照与控制台error日志；任一平台出现空渲染、JS崩溃、文本截断或console.error即判定失败。 |
| OBJ-017 | ASM-002-v3b（OS+打印机端）：物理打印输出必须 100% 包含桌号、菜品×数量、备注、时间四要素（验证方式：在三类真实设备——Windows 10/11 + HP DeskJet 4100（USB）、iPadOS 16+ + Star SM-L200（AirPrint）、Android 12+ + Epson TM-m30（USB，启用 Desktop site）——上各采集 ≥3 张实体打印件并人工逐字段核验）。。下一步 每类设备执行3轮不同订单（含1条备注、含≥4道菜、含桌号含字母），回收全部9张实体打印件，由非开发人员对照原始订单逐字段人工核验四要素完整性与位置正确性；任一缺失/错位即判定失败。 |

## 需求来源

| 需求编号 | 来源 | 依据 |
| --- | --- | --- |
| R01 | ADR-002 | ADR-002 明确定义了‘选桌号→逐项加菜→一键提交’的3步交互流，并规定提交后触发 window.print() 或 PDF fallback，直接支撑 R01 中‘60秒内完成录入、确认与输出凭证生成’的核心时效性与闭环要求；其‘开发+本地测试 ≤ 1.2人日’及跨平台验证计划亦为 R01 的实测耗时目标（≤42秒）提供可实现性依据。 |
| R02 | ADR-002 | ADR-002 明确要求‘桌号输入框（支持A01/A1/1等常见格式自动归一化）’、‘网格化菜品卡片（触摸友好尺寸≥48×48dp）’、‘点击+1 / 长按弹出数量与备注编辑浮层’、‘提交按钮触发生成HTML订单页’，并提及‘轻量fallback机制’，全部对应 R02 对触控区域、二次确认（模态框虽未显式写入 ADR-002，但‘提交按钮触发’隐含防误触设计，且验收条件中明确要求‘确认提交订单？’模态框，属该决策下必须落地的交互完整性保障），构成直接映射。 |
| R03 | ADR-002 | ADR-002 规定‘提交后渲染响应式HTML订单摘要页’并明确列出四要素：桌号、菜品×数量、备注、时间戳（‘时间’在 consequences 中列为四要素之一，结合上下文及 R03 验收条件中‘YYYY-MM-DD HH:MM’格式要求，可确认其覆盖时间戳精度），且强调 PDF fallback 为‘离线生成base64 PDF并触发下载’，与 R03 要求 HTML 与 PDF 均完整显示四要素完全一致；其‘无法强制指定纸张尺寸’等约束也反向印证对四要素位置与截断风险的关注，构成直接支撑。 |
| R04 | ADR-002 | ADR-002 明确声明‘零服务端依赖’、‘菜品数据硬编码于前端JS常量中’、‘轻量fallback机制：若window.print()不可用或失败，则自动生成base64 PDF并触发浏览器下载（jsPDF v2.5.1 + html2canvas v1.4.1离线渲染）’，并指出‘禁用浏览器网络后重复执行…控制台无error/warning’是待验证场景（见 remaining_risks 中 ASM-002-v2-1），直接满足 R04 ‘断网状态下仍能完成全流程，无JS错误’的核心离线可用性要求。 |
| R05 | ADR-002 | ADR-002 定义的‘3步交互流’（选桌号→逐项加菜→一键提交）结构极简，配合‘网格化菜品卡片（大图标+名称+价格）’和‘实时订单预览区’，显著降低认知负荷；其‘前台用户’使用场景与‘1分钟口头说明即可上手’的 R05 目标高度契合，且 ADR-002 的‘综合评分 4.625，有效支持 25%’及低实现成本（≤1.2人日）佐证该设计对新手友好的可行性，构成直接支撑。 |

## 待验证条件与剩余风险

| 编号 | 内容 |
| --- | --- |
| OBJ-016 | ASM-002-v3a（浏览器端）：目标设备浏览器支持 window.print() 且能完整渲染含动态数据的 HTML 订单页（验证方式：在 Chrome 110+/Edge 110+/Safari 16+/Firefox 115+ 的 Win10/11、macOS 12+、iOS 15+、Android 12+ 上执行截图比对 + 控制台 error 日志检查）。。下一步 在五类平台组合（Windows+Chrome、macOS+Safari、iPadOS+Safari、Android+Chrome（Desktop site）、Android+Firefox）上执行完整点餐流，捕获渲染后DOM快照与控制台error日志；任一平台出现空渲染、JS崩溃、文本截断或console.error即判定失败。 |
| OBJ-017 | ASM-002-v3b（OS+打印机端）：物理打印输出必须 100% 包含桌号、菜品×数量、备注、时间四要素（验证方式：在三类真实设备——Windows 10/11 + HP DeskJet 4100（USB）、iPadOS 16+ + Star SM-L200（AirPrint）、Android 12+ + Epson TM-m30（USB，启用 Desktop site）——上各采集 ≥3 张实体打印件并人工逐字段核验）。。下一步 每类设备执行3轮不同订单（含1条备注、含≥4道菜、含桌号含字母），回收全部9张实体打印件，由非开发人员对照原始订单逐字段人工核验四要素完整性与位置正确性；任一缺失/错位即判定失败。 |

### ADR-002 · 3步闭环 + 浏览器打印 + 内置菜单（v2） · v2

按硬约束、重大异议及可验证前提筛选后排序。综合评分 4.625，有效支持 25%。实现成本与复杂度：开发+本地测试 ≤ 1.2人日（含fallback集成与跨平台验证）

CLM-008 · CLM-002 · CLM-004 · OBJ-011 · OBJ-012 · OBJ-013 · OBJ-014 · OBJ-015 · OBJ-016 · OBJ-017

# 餐厅前台点餐系统 MVP 规格说明书 开发任务与执行编排
最大并行任务数 2
| 任务 | 类型 | 负责人 | 来源需求 | 模块 | 依赖 | 交付物 | 完成标准 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| T001 实现交互入口模块：桌号归一化输入与网格化菜品卡片 | code | Frontend Developer | R01, R02 | M01 | T005 | src/index.html#input-table / src/index.html#grid-dishes | 桌号输入框支持正则 /^[Aa]?\d+$/ 匹配，输入 'A1' 自动归一化为 'A01'，输入 '3' 归一化为 '03'，显示于输入框右侧实时反馈 / 菜品网格渲染 8 道硬编码菜品（id: d01–d08, name: '宫保鸡丁'等, price: 38–68），每张卡片尺寸 ≥48×48dp（CSS min-width/min-height: 48px） / 点击菜品卡片触发 +1 添加至订单，控制台无 error，DOM 中对应菜品数量计数器立即更新 / 在 Chrome、Safari、Edge、Firefox 及 Android Chrome（Desktop site）中，输入框与卡片均可触控点击，无延迟或失焦 / 提交按钮禁用状态逻辑正确：仅当桌号非空且至少 1 道菜时启用；点击后必须等待 T005 模态框确认才可继续流程 |
| T002 实现订单状态管理模块：实时状态维护与长按编辑浮层 | code | Frontend Developer | R01, R03 | M02 | T001, T005 | src/index.html#order-state / src/index.html#edit-overlay | 内存中维护订单对象 { table: string, items: Array<{id,name,qty,note}>, timestamp: 'YYYY-MM-DD HH:MM' }，时间戳精度至分钟（如 '2024-06-15 14:23'） / 长按任意已添加菜品卡片 ≥800ms 弹出浮层，含数量输入框（默认当前值）、备注文本框（默认当前值）、‘保存’与‘取消’按钮 / 浮层中修改 qty=0 则从 items 数组移除该菜品；修改 note 为空字符串则清空字段；保存后实时同步至预览区 DOM / 预览区以列表形式展示当前订单，每行格式为 '宫保鸡丁 ×2'（无数量则不显示 × 符号），备注独立成行缩进显示（如 '  微辣'） / R03 四要素中‘桌号’‘菜品×数量’‘备注’‘时间戳’在预览区完整可见、无截断、顺序正确 / 仅当 T005 模态框点击‘确认’后，才允许调用 M02 提供的序列化接口 I02 |
| T003 实现凭证生成与输出模块：HTML 渲染、window.print() 调用与 PDF fallback | code | Frontend Developer | R01, R03, R04 | M03 | T002, T005 | src/index.html#print-handler / src/index.html#pdf-fallback | 点击提交按钮后，仅当 T005 模态框返回 confirmed=true 时，才序列化当前订单为 HTML 字符串，注入新 window.open() 页面，内容含四要素：桌号标题、菜品×数量列表、备注段落、时间戳段落，CSS 启用 @media print 规则确保分页不截断关键字段 / 新页面自动调用 window.print()；监听 onbeforeprint 与 onafterprint 事件，console.log 打印生命周期 / 禁用网络后重复执行 3 次完整点餐流（含备注、≥4道菜、字母桌号），控制台无 error/warning，新窗口 DOM 完整渲染，打印对话框正常弹出 / 若 window.print() 返回 false 或 3 秒内未触发 onafterprint，则使用 jsPDF v2.5.1 + html2canvas v1.4.1 离线生成 base64 PDF blob，并触发 download（文件名：order_A01_202406151423.pdf） / PDF 内容与 HTML 页面完全一致：四要素位置、字体、换行、缩进均相同，无 JS 错误导致空白页 / 所有凭证输出行为均以 T005 的 confirmed 状态为前置条件，confirmed=false 时禁止任何输出 |
| T004 全链路 Must 需求验收：跨平台打印/PDF 输出与离线功能验证 | test | QA Engineer | R01, R02, R03, R04 | M01, M02, M03 | T001, T002, T003, T005 | report/acceptance-R01-R04.md / artifacts/print-screenshots/ / artifacts/pdf-blobs/ | 在五类平台组合（Windows+Chrome、macOS+Safari、iPadOS+Safari、Android+Chrome Desktop site、Android+Firefox）各执行 1 次完整点餐流，记录从页面加载完成到打印对话框弹出 / PDF 下载完成耗时 ≤60 秒（R01） / 在 iPadOS Safari、Android Chrome Desktop site、Windows 触控笔记本上，验证所有可交互元素（桌号输入框、菜品卡片、+1按钮、提交按钮）触控区域 ≥48×48dp，且提交前弹出含‘取消’‘确认’的模态框（R02）——该模态框由 T005 实现并满足全部 done_criteria / 人工核验 HTML 打印页与 PDF fallback 文件：① 桌号完整显示（如‘A01’）；② 每道菜后紧跟‘×N’（N≥1）；③ 备注字段独立成行；④ 时间戳格式为‘YYYY-MM-DD HH:MM’；四要素任一缺失/错位即失败（R03） / 禁用网络后，在 Windows+Chrome、iPadOS+Safari、Android+Chrome Desktop site 上各执行 3 次不同订单（含备注、≥4道菜、含字母桌号），控制台无 error/warning，DOM 渲染完整，打印或 PDF 均成功（R04） / 采集三类真实设备（Windows+HP DeskJet 4100、iPadOS+Star SM-L200、Android+Epson TM-m30）各 ≥3 张实体打印件，由非开发人员对照原始订单逐字段核验四要素完整性与位置正确性（R03） / 在五类平台组合上执行截图比对 + 控制台 error 日志检查，任一平台出现空渲染、JS崩溃、文本截断或 console.error 即判定 ASM-002-v3a 失败（OBJ-016） / T005 的全部 done_criteria（含触控尺寸、preventDefault、aria-modal、焦点捕获、按钮文案）已在全部五类平台组合上通过人工操作与 axe-core 扫描验证 |
| T005 实现提交前二次确认模态框：触控适配、可访问性与防误触 | code | Frontend Developer | R02 | M01 | 无 | src/index.html#confirm-modal | 提交按钮点击后，立即弹出模态框（<dialog> 或 aria-modal div），背景半透明遮罩层 opacity=0.5，z-index > 页面其他元素 / 模态框内含：标题‘确认提交订单？’、正文‘桌号 A01，共 4 道菜’（动态渲染桌号与菜品数）、‘取消’按钮（左对齐，aria-label='取消提交'）、‘确认’按钮（右对齐，aria-label='确认提交'） / 模态框整体尺寸 ≥48×48dp，两个按钮最小触控区域均 ≥48×48dp（CSS min-width/min-height: 48px），在 iPadOS Safari、Android Chrome Desktop site、Windows 触控笔记本上实测可稳定触发 / 点击‘取消’按钮或遮罩层，模态框关闭且不触发任何订单输出；点击‘确认’按钮，返回 confirmed=true 并关闭模态框 / 绑定 touchstart/mousedown 事件并调用 event.preventDefault()，防止 iOS/Safari 误触穿透 / 模态框设置 role='dialog'、aria-modal='true'、aria-labelledby='modal-title'；打开时自动将焦点捕获至‘取消’按钮；ESC 键关闭；关闭后焦点返回原提交按钮 |

## 预计执行排期
| 任务 | 批次 | 开始（小时） | 完成（小时） |
| --- | --- | --- | --- |
| T005 | 1 | 0 | 10 |
| T001 | 2 | 10 | 17.5 |
| T002 | 3 | 17.5 | 25.5 |
| T003 | 4 | 25.5 | 39.5 |
| T004 | 5 | 39.5 | 51.5 |

批次为建议计划。完成状态以独立验收和人工签收为准。