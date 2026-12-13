from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Theme:
    label: str
    scheme: str
    icon_path: str
    background: str
    surface: str
    raised: str
    sidebar: str
    border: str
    strong_border: str
    text: str
    secondary: str
    muted: str
    accent: str
    accent_hover: str
    on_accent: str
    teal: str
    success: str
    warning: str
    danger: str


THEMES = {
    "blueprint": Theme(
        "工程蓝图", "dark", "M3 3h14v14H3zM3 8h14M8 3v14M12 12h5",
        "#0C2C4C", "#12385B", "#19496B", "#0A2541", "#4B7599", "#6D9CBF",
        "#F3F9FF", "#D6E9F9", "#B3D0E6", "#94E4FF", "#76D0F3", "#0A2541",
        "#82DEE1", "#79E5A8", "#FFD383", "#FFB4B9",
    ),
    "terminal": Theme(
        "复古终端", "dark", "M2.5 4h15v12h-15zM5.5 7l3 3-3 3M10.5 13h4",
        "#15120C", "#211C12", "#2D2517", "#19150E", "#655335", "#997744",
        "#FFF1D5", "#E9D2A5", "#C0A97F", "#FFCA68", "#FFB94B", "#251604",
        "#C9D992", "#C1E78C", "#FFD080", "#FFAD91",
    ),
    "editorial": Theme(
        "纸本编辑室", "light", "M4 3h8l4 4v10H4zM12 3v5h4M7 11h6M7 14h6",
        "#F5EDDA", "#FFFAEF", "#F0E6CF", "#EDE2C9", "#CEBEA1", "#9D896A",
        "#2B241D", "#49392C", "#675541", "#983C2C", "#7D3024", "#FFFFFF",
        "#285B58", "#315E3E", "#794E13", "#A13038",
    ),
    "aurora": Theme(
        "极光玻璃", "dark", "M10 2.5l7.5 12.8-7.5 2.2-7.5-2.2zM10 2.5v15M2.5 15.3l7.5-4.8 7.5 4.8",
        "#151128", "#211A38", "#30234D", "#1C1531", "#51436C", "#83719E",
        "#FAF5FF", "#E9DBFA", "#C3B0D9", "#D6ADFF", "#AF99FE", "#211232",
        "#78EADF", "#9CEABC", "#FFD18E", "#FFB0D1",
    ),
    "lab": Theme(
        "彩色实验室", "light", "M3 3h6v6H3zM13.5 2.5a3 3 0 1 0 0 6 3 3 0 1 0 0-6zM5 12l3 5H2zM13 12h4v5h-4z",
        "#FFF6E4", "#FFFCF4", "#F7EBCF", "#F7EED7", "#DCCCB0", "#987D60",
        "#2D202A", "#503B45", "#65505B", "#AD3929", "#922C21", "#FFFFFF",
        "#356553", "#376222", "#7E4B10", "#A52941",
    ),
}


def palette_css() -> str:
    rules = []
    for name, theme in THEMES.items():
        tokens = {
            "bg": theme.background,
            "surface": theme.surface,
            "surface-2": theme.raised,
            "surface-hover": theme.raised,
            "sidebar-bg": theme.sidebar,
            "border": theme.border,
            "border-strong": theme.strong_border,
            "text": theme.text,
            "text-secondary": theme.secondary,
            "text-muted": theme.muted,
            "accent-hover": theme.accent_hover,
            "on-accent": theme.on_accent,
            "on-success": theme.on_accent,
            "grid-dot": f"color-mix(in srgb, {theme.muted} 40%, transparent)",
            "glass": f"color-mix(in srgb, {theme.surface} 90%, transparent)",
            "ambient-top": "none",
            "shadow-sm": "none",
            "shadow-md": "none",
        }
        for role in ("accent", "teal", "success", "warning", "danger"):
            color = getattr(theme, role)
            tokens[role] = color
            tokens[f"{role}-soft"] = f"color-mix(in srgb, {color} 11%, transparent)"
        tokens["accent-border"] = f"color-mix(in srgb, {theme.accent} 60%, {theme.surface})"
        declarations = "\n".join(f"--se-{key}: {value};" for key, value in tokens.items())
        rules.append(f':root[data-se-theme="{name}"] {{\n{declarations}\ncolor-scheme: {theme.scheme};\n}}')
    return "\n".join(rules)


THEME_VARIANTS_CSS = """
.se-theme-gallery {
    margin-top: .5rem;
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: .3rem;
}
.se-theme-gallery .se-theme-btn {
    justify-content: flex-start;
    min-width: 0;
    min-height: 2.1rem;
    gap: .4rem;
    padding-inline: .42rem;
    background: var(--se-surface-2);
    border: 1px solid var(--se-border);
    color: var(--se-text-secondary);
    white-space: normal;
    text-align: left;
}
.se-theme-gallery .se-theme-btn[aria-pressed="true"] {
    background: var(--se-surface);
    border-color: var(--se-accent);
    color: var(--se-accent);
}
.se-theme-btn:focus-visible {
    outline: 2px solid var(--se-accent);
    outline-offset: 1px;
}
.se-theme-swatch {
    width: 1.3rem;
    height: 1.3rem;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
    border: 1px solid var(--preview-accent);
    background: var(--preview-bg);
    color: var(--preview-accent);
    border-radius: .24rem;
}
:root[data-se-theme-variant] :is(
    [data-testid="stBaseButton-primary"], [data-testid="stBaseButton-primaryFormSubmit"]
) {
    border-radius: var(--se-control-radius, 9px) !important;
    box-shadow: var(--se-shadow-sm) !important;
}
:root[data-se-theme-variant] :is(.se-hero, .se-pipe-card, .se-step, .se-task-header, .se-phase-item) {
    border-radius: var(--se-card-radius, 12px);
}
:root[data-se-theme-variant] :is([data-testid="stChatInput"], [data-testid="stChatMessage"]) {
    border-radius: var(--se-card-radius, 12px) !important;
}
:root[data-se-theme-variant] [data-testid="stChatInput"] > div {
    background: var(--se-surface) !important;
    border-radius: inherit;
}
:root[data-se-theme-variant] [data-testid="stChatInput"] > div > div {
    background: transparent !important;
}
:root[data-se-theme-variant] [data-testid="stChatInput"] textarea {
    color: var(--se-text) !important;
}
:root[data-se-theme-variant] [data-testid="stChatInput"] textarea::placeholder {
    color: var(--se-text-muted) !important;
}
:root[data-se-theme-variant] .se-pill.is-live .se-pill-dot { animation: none; }

/* Blueprint: drafting-paper guides stay below the content. */
:root[data-se-theme="blueprint"] {
    --se-card-radius: 2px;
    --se-control-radius: 3px;
    --se-flow-grid: linear-gradient(var(--se-grid-dot) 1px, transparent 1px),
        linear-gradient(90deg, var(--se-grid-dot) 1px, transparent 1px);
}
:root[data-se-theme="blueprint"] .se-hero::before {
    background-image: var(--se-flow-grid);
    opacity: .35;
}
:root[data-se-theme="blueprint"] .se-pipe-card {
    border-left: 2px solid var(--se-accent);
}
:root[data-se-theme="blueprint"] :is(.se-pipe-icon, .se-step-badge) { border-radius: 2px; }

/* Terminal: use monospace for controls and timestamps, keeping Chinese legible. */
:root[data-se-theme="terminal"] {
    --se-card-radius: 3px;
    --se-control-radius: 3px;
    --se-flow-grid: repeating-linear-gradient(0deg, transparent 0 3px, #ffffff08 3px 4px);
}
:root[data-se-theme="terminal"] .se-hero::before { background-image: var(--se-flow-grid); }
:root[data-se-theme="terminal"] :is(.se-hero-title, .se-pipe-title, .se-step-name, .se-phase-name) {
    font-family: var(--se-font-mono), monospace;
}
:root[data-se-theme="terminal"] .se-hero-title::before {
    content: "> ";
    color: var(--se-accent);
}
:root[data-se-theme="terminal"] [data-testid="stChatMessage"] {
    border-inline-start: 2px solid var(--se-border-strong);
}

/* Editorial: solid paper surfaces, serif headings and margin rules. */
:root[data-se-theme="editorial"] {
    --se-card-radius: 1px;
    --se-control-radius: 2px;
    --se-flow-grid: linear-gradient(0deg, var(--se-border) 1px, transparent 1px);
}
:root[data-se-theme="editorial"] :is(.se-hero-title, .se-task-title, .se-sec-title, .se-pipe-title) {
    font-family: "Songti SC", "Noto Serif CJK SC", SimSun, Georgia, serif;
}
:root[data-se-theme="editorial"] .se-hero {
    border-block-start: 4px double var(--se-accent);
}
:root[data-se-theme="editorial"] .se-hero::before { display: none; }
:root[data-se-theme="editorial"] .se-pipe-card { background: var(--se-surface); border-width: 0 0 1px; }
:root[data-se-theme="editorial"] .se-step[data-state="done"] .se-step-badge {
    background: transparent;
    color: var(--se-success);
    border-radius: 2px;
}

/* Aurora: a solid reading canvas, with colored light on the hero and controls. */
:root[data-se-theme="aurora"] {
    --se-card-radius: 22px;
    --se-control-radius: 999px;
    --se-shadow-md: 0 10px 32px #08041270;
}
:root[data-se-theme="aurora"] .se-hero {
    background: radial-gradient(ellipse at 8% 0%, #504074 0%, transparent 65%),
        radial-gradient(ellipse at 94% 20%, #225456 0%, transparent 54%), var(--se-surface);
}
:root[data-se-theme="aurora"] .se-hero::before { opacity: .32; }
:root[data-se-theme="aurora"] .se-pipe-card {
    background: var(--se-glass);
    backdrop-filter: blur(10px);
}
:root[data-se-theme="aurora"] .se-pipe-icon { border-radius: 50%; }

/* Color lab: a different geometry and tone for each ordered phase. */
:root[data-se-theme="lab"] {
    --se-card-radius: 22px;
    --se-control-radius: 18px;
    --se-shadow-sm: 2px 2px 0 #a0896c;
    --se-shadow-md: 4px 5px 0 #a0896c;
}
:root[data-se-theme="lab"] .se-hero::before { opacity: .42; }
:root[data-se-theme="lab"] :is(.se-pipe-card, .se-step):nth-child(1) { --phase-bg: #FADBCB; --phase-ink: #833322; --phase-radius: 50%; }
:root[data-se-theme="lab"] :is(.se-pipe-card, .se-step):nth-child(2) { --phase-bg: #E4EFBB; --phase-ink: #465C19; --phase-radius: 5px; }
:root[data-se-theme="lab"] :is(.se-pipe-card, .se-step):nth-child(3) { --phase-bg: #EDE0FC; --phase-ink: #57377B; --phase-radius: 10px 2px; }
:root[data-se-theme="lab"] :is(.se-pipe-card, .se-step):nth-child(4) { --phase-bg: #CDEDE3; --phase-ink: #245952; --phase-radius: 3px 10px; }
:root[data-se-theme="lab"] .se-pipe-card,
:root[data-se-theme="lab"] .se-step[data-state="active"] { background: var(--phase-bg); }
:root[data-se-theme="lab"] :is(.se-pipe-icon, .se-step-badge) {
    background: var(--phase-ink);
    color: white;
    border-radius: var(--phase-radius);
}

@keyframes se-blueprint-trace {
    from { opacity: .45; }
    to { opacity: 1; }
}
@keyframes se-aurora-reveal {
    from { opacity: .7; }
    to { opacity: 1; }
}
@keyframes se-lab-step {
    45% { transform: scale(1.045); }
}
@media (prefers-reduced-motion: no-preference) {
    :root[data-se-theme="blueprint"] .workflow-node[data-state="running"],
    :root[data-se-theme="blueprint"] .workflow-edges .taken {
        animation: se-blueprint-trace 360ms ease-out both;
    }
    :root[data-se-theme="aurora"] .st-key-build-panel {
        animation: se-aurora-reveal 200ms ease-out both;
    }
    :root[data-se-theme="lab"] .se-step[data-state="active"] {
        animation: se-lab-step 300ms ease-out;
    }
}
@media (prefers-reduced-motion: reduce) {
    :root[data-se-theme-variant] :is(.se-pipe-card, .se-theme-btn, .workflow-canvas button) {
        transition: none !important;
    }
    :root[data-se-theme-variant] .se-pipe-card:hover { transform: none; }
}
"""
