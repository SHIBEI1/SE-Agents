from __future__ import annotations

from collections.abc import Sequence

from integration.planning import PageSpec, VisualDesignSystem


def default_vislexicon_system(title: str = "") -> VisualDesignSystem:
    """生成遵循 taste-mode | VisLexicon 9 节工程规范的 Precision Campus Light 基线。"""
    subject = title.strip() or "Web 应用"
    return VisualDesignSystem(
        style_name="Precision Campus Light（校园精工浅色 · VisLexicon）",
        north_star=(
            f"面向「{subject}」的功能优先精工浅色界面：借鉴 Linear / Stripe 的克制工具理性，"
            "以清晰的信息层级、1px 发丝边框和极低视觉噪音承接多角色高频业务操作；"
            "强调色占视口面积严格控制在 5% 以内，禁止装饰性渐变与 neon/blur-3xl 光晕。"
        ),
        color_tokens={
            "canvas": "#F8FAFC | oklch(0.984 0.003 247.86) | 页面底层画布",
            "surface": "#FFFFFF | oklch(1.000 0.000 0) | 卡片、表单与数据表表面",
            "subtle": "#F1F5F9 | oklch(0.968 0.007 247.90) | 次级工具条与表头底色",
            "text_primary": "#0F172A | oklch(0.208 0.042 265.75) | 主标题与正文（对比度 >= 15:1，AAA）",
            "text_secondary": "#475569 | oklch(0.446 0.043 257.28) | 辅助说明与字段标签（对比度 >= 6.8:1，AA+）",
            "border_subtle": "#E2E8F0 | oklch(0.929 0.013 255.51) | 1px 发丝分隔线与控件边框",
            "accent": "#2563EB | oklch(0.546 0.245 262.88) | 主操作按钮、当前导航与焦点环（白字对比度 >= 4.5:1，AA）",
            "accent_hover": "#1D4ED8 | oklch(0.488 0.243 264.38) | 主操作悬停态",
            "state_success": "#059669 | oklch(0.596 0.145 163.23) | 已发布、报名成功等正向状态",
            "state_warning": "#D97706 | oklch(0.666 0.179 58.32) | 待审核、名额紧张等警示状态",
            "state_danger": "#DC2626 | oklch(0.577 0.245 27.33) | 校验失败、删除与权限拒绝",
        },
        typography=[
            "无衬线字体栈：system-ui, -apple-system, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif",
            "等宽字体栈：ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace（用于 ID、代码与接口状态）",
            "字阶体系：Hero 1.75rem/1.25、Section 1.25rem/1.35、Card Title 1rem/1.4、Body 0.9375rem/1.6、Micro 0.75rem/1.4",
            "数值与时间对齐：表格计数、容量、日期时间强制使用 font-variant-numeric: tabular-nums",
            "阅读宽度与折行：说明文字与表单提示 max-width: 64ch；标题 text-wrap: balance，正文 text-wrap: pretty",
            "中文光学字重上限：<= 14px 的中文正文、标签与徽标字重上限为 500，避免小字发糊",
        ],
        spacing_grid=[
            "间距节律：4px 微距（图标与文字/标签间距）、8px 基础单位（8 / 12 / 16 / 24 / 32 / 48px）",
            "页面容器：max-width: 1120px 居中，水平内边距桌面 24px、移动端 16px",
            "格式塔邻近律：模块间外间距（>= 24px）严格大于模块内间距（12–16px），防止视觉粘连",
            "标题锚定比例：章节标题上方留白大于下方留白（如 margin-top: 32px; margin-bottom: 12px）",
            "响应式断点：< 768px 单列堆叠且表单全宽；>= 768px 启用多列卡片网格与并排工具栏",
        ],
        elevation_borders=[
            "层级体系：L0 画布（--bg-canvas）、L1 卡片与表单（--bg-surface + 1px 发丝边框 + 极轻阴影）、L2 悬浮菜单/提示、L3 模态框",
            "发丝边框：统一使用 1px solid var(--border-subtle)，禁止厚重深色描边或双重嵌套边框",
            "同心圆角公式：R_inner = max(0px, R_outer - P)（卡片外圆角 10px，内嵌按钮/输入框圆角 6px，徽标 pill 9999px）",
            "严格 z-index 阶梯：0 正文流 / 10 吸顶工具栏 / 40 下拉面板 / 80 全局提示 / 100 模态框",
        ],
        motion_rules=[
            "性能约束：仅允许对 transform 与 opacity 执行过渡，禁止动画 width/height/top/left/box-shadow 大面积重绘",
            "统一曲线与时长：150ms cubic-bezier(0.2, 0, 0, 1) 用于按钮悬停、状态切换与轻入场",
            "无障碍减弱动态回退：必须包含 @media (prefers-reduced-motion: reduce)，禁用动画并将过渡时长压至 0.01ms",
        ],
        component_anatomy=[
            "Button：min-height 36px，内边距 8px 16px，圆角 6px；区分主（--accent）、次（描边）、危险（--state-danger）；必须具备 :hover、:focus-visible、:disabled 态",
            "Card：--bg-surface 背景 + 1px solid var(--border-subtle) + 圆角 10px + 内边距 20px；内部标题、元信息、操作区垂直分层",
            "Input / Form：明确 label 关联与 placeholder/辅助提示（标明必填、最小长度或时间格式）；收到 422 且含 error.fields 时逐条渲染到提示区",
            "Data Table：表头使用 --bg-subtle 背景与 12px/500 次级字色；数字与时间列右对齐并启用 tabular-nums；空态提供清晰引导文案",
            "Badge / Status Pill：2–4 字状态短语，圆角 9999px，低饱和浅底配深色语义字（对比度 >= 4.5:1）",
            "Alert / Empty / Loading State：错误、成功、空态、加载态使用统一语义边框与浅底色块，禁止只弹窗或静默失败",
        ],
        anti_patterns=[
            "禁止纯黑 #000000 文字配纯白 #FFFFFF 背景（刺眼） → 改用 --text-primary (#0F172A) 与 --bg-surface (#FFFFFF)",
            "禁止 blur-3xl 霓虹光晕、大面积炫彩渐变与紫蓝 AI-slop 玻璃拟态 → 改用 1px 发丝边框与克制单色强调",
            "禁止省略 :focus-visible 键盘焦点环或 outline: none 无替代方案 → 改用 2px solid var(--accent) 与 outline-offset: 2px",
            "禁止缺少 @media (prefers-reduced-motion: reduce) → 必须显式提供减弱动态回退",
            "禁止吞掉后端 422 error.fields 只显示笼统 error.message → 必须逐字段拼接或列表渲染错误详情",
            "禁止出现只有 id 无事件绑定的空壳按钮 → 每个 type='button' 静态按钮必须绑定真实 click 逻辑或声明 data-action/onclick",
            "禁止硬编码杂乱魔法色值 → 优先引用 :root 语义 CSS 自定义属性",
        ],
        css_variables={
            "--bg-canvas": "#F8FAFC",
            "--bg-surface": "#FFFFFF",
            "--bg-subtle": "#F1F5F9",
            "--text-primary": "#0F172A",
            "--text-secondary": "#475569",
            "--border-subtle": "#E2E8F0",
            "--accent": "#2563EB",
            "--accent-hover": "#1D4ED8",
            "--state-success": "#059669",
            "--state-warning": "#D97706",
            "--state-danger": "#DC2626",
            "--radius-outer": "10px",
            "--radius-inner": "6px",
            "--font-sans": "system-ui, -apple-system, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif",
            "--font-mono": "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace",
            "--text-hero": "1.75rem",
            "--text-section": "1.25rem",
            "--text-card": "1rem",
            "--text-body": "0.9375rem",
            "--text-micro": "0.75rem",
            "--container-max": "1120px",
            "--shadow-card": "0 1px 2px rgba(15, 23, 42, 0.05)",
            "--motion-fast": "150ms cubic-bezier(0.2, 0, 0, 1)",
            "--z-toolbar": "10",
            "--z-popover": "40",
            "--z-toast": "80",
            "--z-modal": "100",
        },
        verification_checklist=[
            "CSS :root 定义完整语义令牌（画布/表面/文字/边框/强调色/状态色/圆角/动效）",
            "未使用纯 #000000 配 #FFFFFF，未出现 blur-3xl 或大面积霓虹渐变",
            "所有数字、计数与日期时间列启用 font-variant-numeric: tabular-nums",
            "所有可交互控件定义清晰 :focus-visible 焦点环",
            "CSS 包含 @media (prefers-reduced-motion: reduce) 回退规则",
            "正文与提示遵循 64ch 可读宽度，容器满足 < 768px / >= 768px 响应式断点",
            "所有表单提供必填/格式提示，422 error.fields 可逐条渲染展示",
            "所有静态按钮均有真实 click 事件绑定（0 个 unbound_button_action）",
            "空态、加载态、成功态、错误态与未登录态均具备明确视觉反馈",
        ],
    )


def compact_visual_context(system: VisualDesignSystem) -> dict:
    """生成精简、低 token 占用的视觉规范上下文，供代码规划与前端文件生成注入。"""
    return {
        "规范来源": "taste-mode | VisLexicon（9 节工程级 DESIGN.md）",
        "风格": system.style_name,
        "北极星": system.north_star,
        "css_variables": system.css_variables,
        "排版硬约束": system.typography,
        "布局与断点": system.spacing_grid,
        "层级与圆角": system.elevation_borders,
        "动效约束": system.motion_rules,
        "组件解剖": system.component_anatomy,
        "反模式禁令": system.anti_patterns,
    }


def _bullet_lines(items: Sequence[str]) -> str:
    return "\n".join(f"- {item}" for item in items) if items else "- 沿用系统默认基线"


def _escape_cell(value: str) -> str:
    return value.replace("|", "｜").replace("\n", " ").strip() or "—"


def render_design_md(
    title: str,
    system: VisualDesignSystem,
    pages: Sequence[PageSpec] = (),
) -> str:
    """渲染完整的 9 节 VisLexicon DESIGN.md 文档（附带 :root CSS 与页面 DOM 契约表）。"""
    heading = title.strip() or "应用项目"
    token_rows = "\n".join(
        f"| `{name}` | {_escape_cell(desc)} |"
        for name, desc in system.color_tokens.items()
    ) or "| — | 未指定 |"
    var_lines = "\n".join(f"  {key}: {value};" for key, value in system.css_variables.items())
    checklist_lines = "\n".join(f"- [ ] {item}" for item in system.verification_checklist)
    parts = [
        f"# {heading} · 前端视觉与交互设计规范（DESIGN.md）",
        "> 基于 [taste-mode | VisLexicon](https://taste-mode.com/) 9 节工程化 `DESIGN.md` 标准生成。",
        "## 1. 审美北极星与视觉签名（Aesthetic North Star）",
        f"**风格定位**：{system.style_name or 'Precision Campus Light'}\n\n{system.north_star}",
        "## 2. 语义色彩令牌（Semantic Color Tokens）",
        "| 语义名称 | 值（HEX / OKLCH / 用途与对比度） |\n| --- | --- |\n" + token_rows,
        "## 3. 字体排版与光学规则（Typography & Optical Rules）",
        _bullet_lines(system.typography),
        "## 4. 间距节律、网格与断点（Spacing, Grid & Breakpoints）",
        _bullet_lines(system.spacing_grid),
        "## 5. 层级、1px 发丝边框与同心圆角（Elevation & Materiality）",
        _bullet_lines(system.elevation_borders),
        "## 6. 动效编排与减弱动态回退（Motion & Reduced Motion）",
        _bullet_lines(system.motion_rules),
        "## 7. 组件解剖与交互状态（Component Anatomy）",
        _bullet_lines(system.component_anatomy),
        "## 8. 反模式禁用表（Anti-Patterns Ban List）",
        _bullet_lines(system.anti_patterns),
        "## 9. 可复制 `:root` CSS 自定义属性与交付自检清单",
        (
            "```css\n"
            ":root {\n"
            f"{var_lines}\n"
            "}\n\n"
            ":focus-visible {\n"
            "  outline: 2px solid var(--accent);\n"
            "  outline-offset: 2px;\n"
            "}\n\n"
            "@media (prefers-reduced-motion: reduce) {\n"
            "  *, *::before, *::after {\n"
            "    animation-duration: 0.01ms !important;\n"
            "    animation-iteration-count: 1 !important;\n"
            "    transition-duration: 0.01ms !important;\n"
            "    scroll-behavior: auto !important;\n"
            "  }\n"
            "}\n"
            "```"
        ),
        "### Agent 交付自检清单\n\n" + checklist_lines,
    ]
    if pages:
        mode_labels = {
            "spa_fetch": "静态页 + JS Fetch",
            "ssr_simple": "服务端简单占位渲染",
            "static": "纯静态页面",
        }
        rows = "\n".join(
            "| "
            + " | ".join(
                _escape_cell(col)
                for col in (
                    p.id,
                    p.name,
                    p.route,
                    mode_labels.get(p.render_mode, p.render_mode),
                    p.layout_region or "标准主容器（max-width: 1120px）",
                    "、".join(p.components) or "—",
                    "、".join(p.dom_contract) or "—",
                    "、".join(p.states) or "—",
                )
            )
            + " |"
            for p in pages
        )
        parts.extend([
            "## 附录：页面布局区域与 DOM 契约总览",
            "| 编号 | 页面 | 路由 | 渲染方式 | 布局区域 | 核心控件 | DOM 契约 | 界面状态 |\n"
            "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
            + rows,
        ])
    return "\n\n".join(parts) + "\n"
