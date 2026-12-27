from __future__ import annotations

from html import escape
from json import dumps
from urllib.parse import quote

import streamlit as st

from integration.ui_palettes import THEME_VARIANTS_CSS, THEMES, palette_css

FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
    "<defs>"
    '<linearGradient id="se-fav" x1="0" y1="0" x2="1" y2="1">'
    '<stop offset="0%" stop-color="#2563EB"/>'
    '<stop offset="100%" stop-color="#0D9488"/>'
    "</linearGradient>"
    "</defs>"
    '<rect x="2" y="2" width="28" height="28" rx="8" fill="url(#se-fav)"/>'
    '<path d="M16 7.5L23.5 12v8L16 24.5 8.5 20v-8L16 7.5z" fill="none" '
    'stroke="#FFFFFF" stroke-width="1.8" stroke-linejoin="round"/>'
    '<circle cx="16" cy="16" r="2.6" fill="#FFFFFF"/>'
    '<path d="M16 13.4V7.5M18.2 17.3l5.3 2.7M13.8 17.3L8.5 20" '
    'stroke="#FFFFFF" stroke-width="1.4" stroke-linecap="round" opacity="0.85"/>'
    "</svg>"
)

_RAW_LOGO = (
    '<svg viewBox="0 0 36 36" fill="none" xmlns="http://www.w3.org/2000/svg" '
    'aria-hidden="true">'
    "<defs>"
    '<linearGradient id="se-brand-g" x1="2" y1="2" x2="34" y2="34" '
    'gradientUnits="userSpaceOnUse">'
    '<stop offset="0%" stop-color="#2563EB"/>'
    '<stop offset="100%" stop-color="#0D9488"/>'
    "</linearGradient>"
    "</defs>"
    '<rect x="2" y="2" width="32" height="32" rx="9" fill="url(#se-brand-g)"/>'
    '<path d="M18 8.5L26 13.2v9.6L18 27.5l-8-4.7v-9.6L18 8.5z" '
    'stroke="rgba(255,255,255,0.92)" stroke-width="1.6" stroke-linejoin="round"/>'
    '<path d="M18 14.8L21.5 18 18 21.2 14.5 18 18 14.8z" fill="#FFFFFF"/>'
    '<circle cx="18" cy="8.5" r="1.7" fill="#FFFFFF"/>'
    '<circle cx="26" cy="22.8" r="1.7" fill="#FFFFFF"/>'
    '<circle cx="10" cy="22.8" r="1.7" fill="#FFFFFF"/>'
    "</svg>"
)

_RAW_ICONS: dict[str, str] = {
    "sun": (
        '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" '
        'stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">'
        '<circle cx="10" cy="10" r="3.6"/>'
        '<path d="M10 2.5v1.8M10 15.7v1.8M4.7 4.7l1.3 1.3M14 14l1.3 1.3'
        'M2.5 10h1.8M15.7 10h1.8M4.7 15.3L6 14M14 6l1.3-1.3"/>'
        "</svg>"
    ),
    "moon": (
        '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" '
        'stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M16.2 12.1A6.5 6.5 0 0 1 7.9 3.8a6.8 6.8 0 1 0 8.3 8.3z"/>'
        "</svg>"
    ),
    "monitor": (
        '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" '
        'stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">'
        '<rect x="2.75" y="3.5" width="14.5" height="9.75" rx="2"/>'
        '<path d="M7 16.5h6M10 13.25v3.25"/>'
        "</svg>"
    ),
    "idea": (
        '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" '
        'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M7.5 14.5h5M8.2 17h3.6M10 2.8a5 5 0 0 0-3.2 8.8c.7.6 1 1.2 1.1 1.9h4.2'
        'c.1-.7.4-1.3 1.1-1.9A5 5 0 0 0 10 2.8z"/>'
        "</svg>"
    ),
    "deliberate": (
        '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" '
        'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'
        '<circle cx="6" cy="6" r="2.2"/><circle cx="14" cy="6" r="2.2"/>'
        '<circle cx="10" cy="14.2" r="2.2"/>'
        '<path d="M7.9 7.2L10 12M12.1 7.2L10 12M8.2 6h3.6"/>'
        "</svg>"
    ),
    "orchestrate": (
        '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" '
        'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'
        '<rect x="3" y="4" width="6" height="3" rx="1"/>'
        '<rect x="7" y="9" width="8" height="3" rx="1"/>'
        '<rect x="5" y="14" width="12" height="3" rx="1"/>'
        '<path d="M6 7v3.5h1M11 12v2"/>'
        "</svg>"
    ),
    "build": (
        '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" '
        'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M10 2.6L16.5 6.3v7.4L10 17.4l-6.5-3.7V6.3L10 2.6z"/>'
        '<path d="M10 10l6.5-3.7M10 10v7.4M10 10L3.5 6.3"/>'
        "</svg>"
    ),
    "layers": (
        '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" '
        'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M10 3l7 3.8-7 3.8-7-3.8L10 3z"/>'
        '<path d="M3 10.2l7 3.8 7-3.8M3 13.5l7 3.8 7-3.8"/>'
        "</svg>"
    ),
    "cpu": (
        '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" '
        'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'
        '<rect x="5.5" y="5.5" width="9" height="9" rx="1.6"/>'
        '<rect x="8" y="8" width="4" height="4" rx=".6"/>'
        '<path d="M8 2.8v2.7M12 2.8v2.7M8 14.5v2.7M12 14.5v2.7'
        'M2.8 8h2.7M2.8 12h2.7M14.5 8h2.7M14.5 12h2.7"/>'
        "</svg>"
    ),
    "shield": (
        '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" '
        'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M10 2.8l6 2.4v4.6c0 3.7-2.6 6.4-6 7.4-3.4-1-6-3.7-6-7.4V5.2l6-2.4z"/>'
        '<path d="M7.6 10.2l1.6 1.6 3.3-3.4"/>'
        "</svg>"
    ),
    "workflow": (
        '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" '
        'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'
        '<rect x="2.8" y="3.2" width="5.2" height="4.4" rx="1.2"/>'
        '<rect x="12" y="3.2" width="5.2" height="4.4" rx="1.2"/>'
        '<rect x="7.4" y="12.4" width="5.2" height="4.4" rx="1.2"/>'
        '<path d="M8 5.4h4M5.4 7.6v2.3h4.6v2.5M14.6 7.6v2.3H10"/>'
        "</svg>"
    ),
    "activity": (
        '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" '
        'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M2.5 10.5h3.2l2.1-5.2 3.8 9.4 2.2-4.2h3.7"/>'
        "</svg>"
    ),
    "check": (
        '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" '
        'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M4.8 10.4l3.3 3.3 7.1-7.3"/>'
        "</svg>"
    ),
}

def _data_uri(svg: str) -> str:
    if 'xmlns=' not in svg:
        svg = svg.replace('<svg ', '<svg xmlns="http://www.w3.org/2000/svg" ', 1)
    return "data:image/svg+xml," + quote(svg, safe="")


for _name, _theme in THEMES.items():
    _RAW_ICONS[_name] = (
        '<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" '
        'stroke-width="1.55" stroke-linecap="round" stroke-linejoin="round">'
        f'<path d="{_theme.icon_path}"/></svg>'
    )


# st.html sanitises inline <svg>, so icons are rendered as CSS masks / backgrounds instead.
ICONS: dict[str, str] = {name: f'<i class="se-ico se-ico-{name}"></i>' for name in _RAW_ICONS}
LOGO_SVG = '<i class="se-logo"></i>'
_ICON_CSS = "".join(
    f'.se-ico-{name}{{--ico:url("{_data_uri(svg)}")}}' for name, svg in _RAW_ICONS.items()
) + f'.se-logo{{background-image:url("{_data_uri(_RAW_LOGO)}")}}'

_THEME_CSS = """
<style id="se-theme-system">
:root {
    --se-font-sans: "Inter", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei",
                    -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    --se-font-mono: "JetBrains Mono", "SF Mono", "Fira Code", ui-monospace, monospace;

    --se-bg: #F7F8FB;
    --se-surface: #FFFFFF;
    --se-surface-2: #F1F5F9;
    --se-surface-hover: #E9EFF7;
    --se-sidebar-bg: #EFF2F7;
    --se-border: #E2E8F0;
    --se-border-strong: #CBD5E1;
    --se-text: #0F172A;
    --se-text-secondary: #334155;
    --se-text-muted: #64748B;

    --se-accent: #2563EB;
    --se-accent-hover: #1D4ED8;
    --se-accent-soft: rgba(37, 99, 235, 0.09);
    --se-accent-border: rgba(37, 99, 235, 0.28);
    --se-teal: #0D9488;
    --se-teal-soft: rgba(13, 148, 136, 0.10);
    --se-success: #059669;
    --se-success-soft: rgba(5, 150, 105, 0.11);
    --se-warning: #D97706;
    --se-warning-soft: rgba(217, 119, 6, 0.12);
    --se-danger: #DC2626;
    --se-danger-soft: rgba(220, 38, 38, 0.10);

    --se-shadow-sm: 0 1px 2px rgba(15, 23, 42, 0.05), 0 1px 3px rgba(15, 23, 42, 0.03);
    --se-shadow-md: 0 8px 24px -6px rgba(15, 23, 42, 0.08), 0 2px 6px rgba(15, 23, 42, 0.04);
    --se-glass: rgba(255, 255, 255, 0.84);
    --se-grid-dot: rgba(100, 116, 139, 0.22);
    --se-ambient-top: radial-gradient(70% 340px at 50% -40px, rgba(37, 99, 235, 0.065),
        transparent 72%);
    color-scheme: light;
}

@media (prefers-color-scheme: dark) {
    :root:not([data-se-theme="light"]) {
        --se-bg: #0B0F17;
        --se-surface: #121926;
        --se-surface-2: #172030;
        --se-surface-hover: #1D283C;
        --se-sidebar-bg: #0D121C;
        --se-border: #1F2A3D;
        --se-border-strong: #2E3D57;
        --se-text: #F1F5F9;
        --se-text-secondary: #CBD5E1;
        --se-text-muted: #94A3B8;

        --se-accent: #3B82F6;
        --se-accent-hover: #60A5FA;
        --se-accent-soft: rgba(59, 130, 246, 0.15);
        --se-accent-border: rgba(59, 130, 246, 0.36);
        --se-teal: #14B8A6;
        --se-teal-soft: rgba(20, 184, 166, 0.14);
        --se-success: #10B981;
        --se-success-soft: rgba(16, 185, 129, 0.15);
        --se-warning: #F59E0B;
        --se-warning-soft: rgba(245, 158, 11, 0.16);
        --se-danger: #F87171;
        --se-danger-soft: rgba(248, 113, 113, 0.15);

        --se-shadow-sm: 0 1px 2px rgba(0, 0, 0, 0.35), 0 1px 3px rgba(0, 0, 0, 0.22);
        --se-shadow-md: 0 12px 32px -8px rgba(0, 0, 0, 0.55), 0 2px 8px rgba(0, 0, 0, 0.30);
        --se-glass: rgba(13, 18, 28, 0.82);
        --se-grid-dot: rgba(148, 163, 184, 0.18);
        --se-ambient-top: radial-gradient(70% 340px at 50% -40px, rgba(59, 130, 246, 0.13),
            transparent 72%);
        color-scheme: dark;
    }
}

:root[data-se-theme="light"] {
    --se-bg: #F7F8FB;
    --se-surface: #FFFFFF;
    --se-surface-2: #F1F5F9;
    --se-surface-hover: #E9EFF7;
    --se-sidebar-bg: #EFF2F7;
    --se-border: #E2E8F0;
    --se-border-strong: #CBD5E1;
    --se-text: #0F172A;
    --se-text-secondary: #334155;
    --se-text-muted: #64748B;
    --se-accent: #2563EB;
    --se-accent-hover: #1D4ED8;
    --se-accent-soft: rgba(37, 99, 235, 0.09);
    --se-accent-border: rgba(37, 99, 235, 0.28);
    --se-teal: #0D9488;
    --se-teal-soft: rgba(13, 148, 136, 0.10);
    --se-success: #059669;
    --se-success-soft: rgba(5, 150, 105, 0.11);
    --se-warning: #D97706;
    --se-warning-soft: rgba(217, 119, 6, 0.12);
    --se-danger: #DC2626;
    --se-danger-soft: rgba(220, 38, 38, 0.10);
    --se-shadow-sm: 0 1px 2px rgba(15, 23, 42, 0.05), 0 1px 3px rgba(15, 23, 42, 0.03);
    --se-shadow-md: 0 8px 24px -6px rgba(15, 23, 42, 0.08), 0 2px 6px rgba(15, 23, 42, 0.04);
    --se-glass: rgba(255, 255, 255, 0.84);
    --se-grid-dot: rgba(100, 116, 139, 0.22);
    --se-ambient-top: radial-gradient(70% 340px at 50% -40px, rgba(37, 99, 235, 0.065),
        transparent 72%);
    color-scheme: light;
}

:root[data-se-theme="dark"] {
    --se-bg: #0B0F17;
    --se-surface: #121926;
    --se-surface-2: #172030;
    --se-surface-hover: #1D283C;
    --se-sidebar-bg: #0D121C;
    --se-border: #1F2A3D;
    --se-border-strong: #2E3D57;
    --se-text: #F1F5F9;
    --se-text-secondary: #CBD5E1;
    --se-text-muted: #94A3B8;
    --se-accent: #3B82F6;
    --se-accent-hover: #60A5FA;
    --se-accent-soft: rgba(59, 130, 246, 0.15);
    --se-accent-border: rgba(59, 130, 246, 0.36);
    --se-teal: #14B8A6;
    --se-teal-soft: rgba(20, 184, 166, 0.14);
    --se-success: #10B981;
    --se-success-soft: rgba(16, 185, 129, 0.15);
    --se-warning: #F59E0B;
    --se-warning-soft: rgba(245, 158, 11, 0.16);
    --se-danger: #F87171;
    --se-danger-soft: rgba(248, 113, 113, 0.15);
    --se-shadow-sm: 0 1px 2px rgba(0, 0, 0, 0.35), 0 1px 3px rgba(0, 0, 0, 0.22);
    --se-shadow-md: 0 12px 32px -8px rgba(0, 0, 0, 0.55), 0 2px 8px rgba(0, 0, 0, 0.30);
    --se-glass: rgba(13, 18, 28, 0.82);
    --se-grid-dot: rgba(148, 163, 184, 0.18);
    --se-ambient-top: radial-gradient(70% 340px at 50% -40px, rgba(59, 130, 246, 0.13),
        transparent 72%);
    color-scheme: dark;
}


.se-ico {
    display: inline-block;
    width: 1em;
    height: 1em;
    flex-shrink: 0;
    background-color: currentColor;
    -webkit-mask: var(--ico) center / contain no-repeat;
    mask: var(--ico) center / contain no-repeat;
}
.se-logo {
    display: block;
    width: 100%;
    height: 100%;
    background-size: contain;
    background-repeat: no-repeat;
    background-position: center;
}
.se-pipe-icon .se-ico, .se-sec-ico .se-ico { width: 15px; height: 15px; }
.se-sec-ico .se-ico { width: 16px; height: 16px; }
.se-step-badge .se-ico { width: 13px; height: 13px; }
.se-model-pill .se-ico { width: 14px; height: 14px; color: var(--se-teal); }
.se-theme-btn .se-ico { width: 13px; height: 13px; }

/* Use the same canvas color beneath the sticky composer. */
[data-testid="stBottom"] {
    background: var(--se-bg) !important;
}
[data-testid="stBottom"] > div,
[data-testid="stBottomBlockContainer"] {
    background: transparent !important;
}

/* Global typography & shell */
html, body, .stApp {
    font-family: var(--se-font-sans);
    background-color: var(--se-bg) !important;
    color: var(--se-text) !important;
}
.stApp {
    background-image: var(--se-ambient-top);
    background-attachment: fixed;
}
[data-testid="stAppViewContainer"],
section.stMain,
[data-testid="stMain"] {
    background: transparent !important;
    color: var(--se-text);
}
[data-testid="stAppDeployButton"] { display: none !important; }
/* Keep MainMenu mounted off-screen so programmatic theme sync remains operational */
[data-testid="stMainMenu"] {
    position: fixed !important;
    top: -9999px !important;
    left: -9999px !important;
    opacity: 0 !important;
    width: 1px !important;
    height: 1px !important;
    overflow: hidden !important;
}
html[data-se-theme-syncing] [data-testid="stMainMenuPopover"] {
    visibility: hidden !important;
    pointer-events: none !important;
    opacity: 0 !important;
}
[data-testid="stHeader"] {
    background: transparent !important;
    backdrop-filter: none;
}
[data-testid="stMainBlockContainer"] {
    max-width: 1060px;
    padding: 3.15rem 2.25rem 5.5rem;
}

/* Sidebar styling */
[data-testid="stSidebar"] {
    background-color: var(--se-sidebar-bg) !important;
    border-right: 1px solid var(--se-border) !important;
}
[data-testid="stSidebar"] > div:first-child {
    background-color: var(--se-sidebar-bg) !important;
}
[data-testid="stSidebar"] [data-testid="stSidebarContent"] {
    display: flex;
    flex-direction: column;
}
[data-testid="stSidebar"] [data-testid="stSidebarUserContent"] {
    padding-top: 0.75rem;
    padding-bottom: 1.25rem;
}
[data-testid="stSidebar"] button[kind="tertiary"] {
    justify-content: flex-start;
    text-align: left;
    border-radius: 9px;
    padding: 0.42rem 0.65rem;
    border: 1px solid transparent;
    color: var(--se-text-secondary);
    transition: background-color 140ms ease, color 140ms ease, border-color 140ms ease;
}
[data-testid="stSidebar"] button[kind="tertiary"]:hover {
    background-color: var(--se-surface-hover);
    color: var(--se-text);
}
[data-testid="stSidebar"] button[kind="secondary"] {
    justify-content: flex-start;
    text-align: left;
    border-radius: 9px;
    padding: 0.42rem 0.65rem;
    background-color: var(--se-accent-soft) !important;
    border: 1px solid var(--se-accent-border) !important;
    color: var(--se-accent) !important;
    font-weight: 600;
    box-shadow: var(--se-shadow-sm);
}
[data-testid="stSidebar"] button[kind="tertiary"] p,
[data-testid="stSidebar"] button[kind="secondary"] p {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-size: 0.855rem;
}

/* Headings */
[data-testid="stHeading"] h1 {
    font-size: clamp(1.65rem, 3.2vw, 2.25rem);
    letter-spacing: -0.03em;
    font-weight: 700;
    color: var(--se-text);
}
[data-testid="stHeading"] h2, [data-testid="stHeading"] h3 {
    letter-spacing: -0.02em;
    font-weight: 650;
    color: var(--se-text);
}

/* Cards, Expanders, Containers & Forms */
[data-testid="stExpander"] details {
    background-color: var(--se-surface);
    border: 1px solid var(--se-border);
    border-radius: 12px;
    box-shadow: var(--se-shadow-sm);
    transition: border-color 150ms ease, box-shadow 150ms ease;
}
[data-testid="stExpander"] details:hover {
    border-color: var(--se-border-strong);
}
[data-testid="stExpander"] summary {
    font-weight: 600;
    font-size: 0.92rem;
    color: var(--se-text);
}
[data-testid="stForm"],
[data-testid="stVerticalBlockBorderWrapper"] {
    background-color: var(--se-surface);
    border-color: var(--se-border) !important;
    border-radius: 12px !important;
    box-shadow: var(--se-shadow-sm);
}

/* Buttons */
[data-testid="stBaseButton-primary"],
[data-testid="stBaseButton-primaryFormSubmit"] {
    background: linear-gradient(135deg, var(--se-accent), var(--se-accent-hover)) !important;
    border: 1px solid transparent !important;
    color: var(--se-on-accent, #FFFFFF) !important;
    font-weight: 600 !important;
    border-radius: 9px !important;
    box-shadow: 0 2px 6px rgba(37, 99, 235, 0.24) !important;
    transition: transform 120ms ease, box-shadow 150ms ease, filter 150ms ease !important;
}
[data-testid="stBaseButton-primary"]:hover,
[data-testid="stBaseButton-primaryFormSubmit"]:hover {
    filter: brightness(1.06);
    box-shadow: 0 4px 12px rgba(37, 99, 235, 0.34) !important;
}
[data-testid="stBaseButton-secondary"],
[data-testid="stBaseButton-secondaryFormSubmit"],
[data-testid="stDownloadButton"] button {
    background-color: var(--se-surface) !important;
    border: 1px solid var(--se-border-strong) !important;
    color: var(--se-text) !important;
    border-radius: 9px !important;
    font-weight: 500 !important;
    box-shadow: var(--se-shadow-sm);
    transition: background-color 140ms ease, border-color 140ms ease !important;
}
[data-testid="stBaseButton-secondary"]:hover,
[data-testid="stBaseButton-secondaryFormSubmit"]:hover,
[data-testid="stDownloadButton"] button:hover {
    background-color: var(--se-surface-2) !important;
    border-color: var(--se-accent-border) !important;
}

/* Inputs */
[data-testid="stTextInput"] input,
[data-testid="stTextArea"] textarea,
[data-testid="stNumberInput"] input,
[data-testid="stSelectbox"] [data-baseweb="select"] > div,
[data-testid="stMultiSelect"] [data-baseweb="select"] > div {
    background-color: var(--se-surface) !important;
    border-color: var(--se-border-strong) !important;
    border-radius: 9px !important;
    color: var(--se-text) !important;
}
[data-testid="stTextInput"] input:focus,
[data-testid="stTextArea"] textarea:focus {
    border-color: var(--se-accent) !important;
    box-shadow: 0 0 0 3px var(--se-accent-soft) !important;
}

/* Tabs */
[data-testid="stTabs"] [role="tablist"] {
    gap: 0.25rem;
    border-bottom: 1px solid var(--se-border);
    padding-bottom: 0.15rem;
}
[data-testid="stTabs"] [role="tab"] {
    padding: 0.48rem 0.9rem;
    border-radius: 8px 8px 0 0;
    font-size: 0.875rem;
    font-weight: 550;
    color: var(--se-text-muted);
    transition: color 140ms ease, background-color 140ms ease;
}
[data-testid="stTabs"] [role="tab"]:hover {
    color: var(--se-text);
    background-color: var(--se-surface-2);
}
[data-testid="stTabs"] [role="tab"][aria-selected="true"] {
    color: var(--se-accent);
    font-weight: 650;
}

/* Chat messages & input */
[data-testid="stChatMessage"] {
    border-radius: 14px;
    padding: 0.85rem 1rem;
    margin-bottom: 0.45rem;
    background-color: var(--se-surface);
    border: 1px solid var(--se-border);
    box-shadow: var(--se-shadow-sm);
}
[data-testid="stChatMessage"][aria-label*="你"] {
    background-color: var(--se-accent-soft);
    border-color: var(--se-accent-border);
}
[data-testid="stChatMessageAvatarUser"],
[data-testid="stChatMessageAvatarAssistant"] {
    border-radius: 10px !important;
}
[data-testid="stChatInput"] {
    border-radius: 16px !important;
    border: 1px solid var(--se-border-strong) !important;
    background-color: var(--se-surface) !important;
    box-shadow: var(--se-shadow-md) !important;
}
[data-testid="stChatInput"]:focus-within {
    border-color: var(--se-accent) !important;
    box-shadow: 0 0 0 3px var(--se-accent-soft), var(--se-shadow-md) !important;
}

/* Dataframes, tables, code blocks, alerts */
[data-testid="stDataFrame"],
[data-testid="stTable"] {
    border: 1px solid var(--se-border);
    border-radius: 11px;
    overflow: hidden;
    background-color: var(--se-surface);
}
[data-testid="stCode"] pre,
[data-testid="stCode"] > div {
    border-radius: 10px !important;
    border: 1px solid var(--se-border) !important;
    font-family: var(--se-font-mono) !important;
}
[data-testid="stAlert"] {
    border-radius: 10px !important;
    border-width: 1px !important;
    box-shadow: var(--se-shadow-sm);
}

/* Right Build / Workflow Panel */
.st-key-build-panel-toggle {
    position: fixed;
    top: 0.65rem;
    right: 1rem;
    width: max-content;
    z-index: 999991;
}
.st-key-build-panel-toggle button {
    background: var(--se-glass) !important;
    backdrop-filter: blur(12px);
    -webkit-backdrop-filter: blur(12px);
    border: 1px solid var(--se-border-strong) !important;
    box-shadow: var(--se-shadow-sm) !important;
    font-size: 0.84rem !important;
    padding: 0.35rem 0.8rem !important;
}
main.stMain {
    --build-panel-width: 100%;
}
.st-key-build-panel {
    box-sizing: border-box;
    position: fixed;
    inset: 0 0 0 auto;
    width: var(--build-panel-width);
    z-index: 1010;
    display: flex;
    flex-direction: column;
    gap: 0;
    border-left: 1px solid var(--se-border);
    background: var(--se-surface);
    box-shadow: -8px 0 28px rgba(15, 23, 42, 0.08);
}
.build-panel-header {
    display: flex;
    align-items: center;
    gap: 0.5rem;
    height: 3.5rem;
    padding: 0 10.5rem 0 1.15rem;
    border-bottom: 1px solid var(--se-border);
    background: var(--se-surface);
    color: var(--se-text);
    font-weight: 650;
    font-size: 0.92rem;
    letter-spacing: -0.01em;
}
.build-panel-header svg {
    width: 17px;
    height: 17px;
    color: var(--se-accent);
    flex-shrink: 0;
}
.build-panel-chip {
    font-size: 0.65rem;
    font-weight: 650;
    letter-spacing: 0.06em;
    padding: 0.14rem 0.45rem;
    border-radius: 999px;
    background: var(--se-accent-soft);
    color: var(--se-accent);
    border: 1px solid var(--se-accent-border);
}
.st-key-build-panel > [data-testid="stLayoutWrapper"]:has(> .st-key-build-panel-body) {
    flex: 1;
    min-height: 0;
}
.st-key-build-panel-body {
    box-sizing: border-box;
    height: 100%;
    min-height: 0;
    overflow: auto;
    overscroll-behavior: contain;
    padding: 1.15rem;
    background: var(--se-bg);
}
.st-key-build-panel-body:has(.workflow-canvas) {
    padding: 0.5rem;
    gap: 0;
}
.st-key-build-panel-body :is(
    [data-testid="stLayoutWrapper"], [data-testid="stVerticalBlock"],
    [data-testid="stTabs"], [data-testid="stElementContainer"],
    [data-testid="stHtml"], [role="tabpanel"],
    div:has(> [role="tablist"])
):has(.workflow-canvas) {
    display: flex;
    flex-direction: column;
    flex: 1;
    min-height: 0;
}
.st-key-build-panel-body [role="tabpanel"]:has(.workflow-canvas) [data-testid="stVerticalBlock"] {
    gap: 0;
}
.st-key-build-panel-body [role="tabpanel"][hidden] { display: none; }
.st-key-build-panel-body [role="tablist"] { flex: 0 0 auto; }
.st-key-build-panel-body [data-testid="stElementContainer"]:has([data-workflow-snapshot]) {
    display: none;
}
.build-panel-resize { display: none; }
@media (min-width: 980px) {
    main.stMain {
        --build-panel-width: clamp(18rem, var(--build-panel-preferred, 40vw),
            var(--build-panel-maximum, calc(100vw - 40rem)));
    }
    main.stMain:has(.st-key-build-panel) {
        padding-right: var(--build-panel-width);
    }
    .build-panel-resize {
        display: block;
        position: fixed;
        inset: 0 calc(var(--build-panel-width) - 5px) 0 auto;
        width: 10px;
        z-index: 999991;
        cursor: ew-resize;
        touch-action: none;
    }
    .build-panel-resize:is(:hover, :focus-visible, [data-dragging]) {
        background: linear-gradient(90deg, transparent 4px, var(--se-accent) 4px,
            var(--se-accent) 6px, transparent 6px);
    }
    html:has(.build-panel-resize[data-dragging]) {
        user-select: none;
        cursor: ew-resize;
    }
}
@media (max-width: 680px) {
    [data-testid="stMainBlockContainer"] { padding: 3rem 1rem 4rem; }
}

/* Custom SE-Agents Design System Components */
@keyframes se-pulse {
    0%, 100% { box-shadow: 0 0 0 0 rgba(59, 130, 246, 0.45); }
    60% { box-shadow: 0 0 0 6px rgba(59, 130, 246, 0); }
}

.se-sidebar-brand {
    display: flex;
    align-items: center;
    gap: 0.72rem;
    padding: 0.25rem 0.25rem 0.85rem;
    border-bottom: 1px solid var(--se-border);
    margin-bottom: 0.25rem;
}
.se-sidebar-brand-logo {
    width: 34px;
    height: 34px;
    flex-shrink: 0;
    filter: drop-shadow(0 2px 6px rgba(37, 99, 235, 0.22));
}
.se-sidebar-brand-logo svg { width: 100%; height: 100%; display: block; }
.se-sidebar-brand-title {
    font-size: 0.96rem;
    font-weight: 700;
    letter-spacing: -0.02em;
    color: var(--se-text);
    line-height: 1.2;
}
.se-sidebar-brand-sub {
    font-size: 0.72rem;
    color: var(--se-text-muted);
    margin-top: 0.1rem;
    line-height: 1.2;
}
.se-sidebar-section {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 0.4rem 0.15rem 0.15rem;
    font-size: 0.73rem;
    font-weight: 650;
    letter-spacing: 0.04em;
    color: var(--se-text-muted);
}
.se-sidebar-count {
    font-family: var(--se-font-mono);
    font-size: 0.7rem;
    padding: 0.08rem 0.44rem;
    border-radius: 999px;
    background: var(--se-surface);
    border: 1px solid var(--se-border);
    color: var(--se-text-secondary);
}

/* Theme switcher */
.se-theme-box {
    margin-top: 0.75rem;
    padding-top: 0.75rem;
    border-top: 1px solid var(--se-border);
}
.se-theme-label {
    font-size: 0.72rem;
    font-weight: 600;
    color: var(--se-text-muted);
    margin-bottom: 0.42rem;
    letter-spacing: 0.03em;
}
.se-theme-seg {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 3px;
    padding: 3px;
    border-radius: 10px;
    background: var(--se-surface-2);
    border: 1px solid var(--se-border);
}
.se-theme-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 0.28rem;
    border: none;
    background: transparent;
    color: var(--se-text-muted);
    font-family: var(--se-font-sans);
    font-size: 0.75rem;
    font-weight: 550;
    padding: 0.36rem 0.3rem;
    border-radius: 7px;
    cursor: pointer;
    transition: background-color 140ms ease, color 140ms ease, box-shadow 140ms ease;
    white-space: nowrap;
}
.se-theme-btn svg {
    width: 13px;
    height: 13px;
    flex-shrink: 0;
}
.se-theme-btn:hover {
    color: var(--se-text);
}
.se-theme-btn[aria-pressed="true"] {
    background: var(--se-surface);
    color: var(--se-accent);
    font-weight: 650;
    box-shadow: var(--se-shadow-sm);
}

/* Welcome Hero */
.se-hero {
    position: relative;
    overflow: hidden;
    border-radius: 18px;
    border: 1px solid var(--se-border);
    background: var(--se-surface);
    padding: 2.2rem 2rem 1.8rem;
    margin-bottom: 1.15rem;
    box-shadow: var(--se-shadow-md);
}
.se-hero::before {
    content: "";
    position: absolute;
    inset: 0;
    background-image: radial-gradient(var(--se-grid-dot) 1px, transparent 1px);
    background-size: 20px 20px;
    mask-image: radial-gradient(ellipse at 50% 25%, black 35%, transparent 82%);
    -webkit-mask-image: radial-gradient(ellipse at 50% 25%, black 35%, transparent 82%);
    pointer-events: none;
}
.se-hero-inner {
    position: relative;
    z-index: 1;
}
.se-hero-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 0.75rem;
    margin-bottom: 1.25rem;
}
.se-hero-brand {
    display: inline-flex;
    align-items: center;
    gap: 0.65rem;
}
.se-hero-logo {
    width: 38px;
    height: 38px;
    filter: drop-shadow(0 4px 10px rgba(37, 99, 235, 0.25));
}
.se-hero-logo svg { width: 100%; height: 100%; display: block; }
.se-hero-eyebrow {
    font-family: var(--se-font-mono);
    font-size: 0.72rem;
    font-weight: 600;
    letter-spacing: 0.08em;
    color: var(--se-accent);
    text-transform: uppercase;
}
.se-model-pill {
    display: inline-flex;
    align-items: center;
    gap: 0.42rem;
    padding: 0.3rem 0.72rem;
    border-radius: 999px;
    font-size: 0.76rem;
    font-weight: 550;
    background: var(--se-surface-2);
    border: 1px solid var(--se-border);
    color: var(--se-text-secondary);
}
.se-model-pill svg { width: 14px; height: 14px; color: var(--se-teal); }
.se-model-pill.is-online::before {
    content: "";
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--se-success);
}
.se-model-pill.is-offline::before {
    content: "";
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--se-warning);
}
.se-hero-title {
    font-size: clamp(1.75rem, 3.6vw, 2.35rem);
    font-weight: 750;
    letter-spacing: -0.035em;
    line-height: 1.18;
    color: var(--se-text);
    margin: 0 0 0.55rem;
}
.se-hero-desc {
    font-size: 0.97rem;
    line-height: 1.65;
    color: var(--se-text-secondary);
    max-width: 68ch;
    margin: 0 0 1.4rem;
}
.se-pipeline-row {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 0.65rem;
    margin-bottom: 1.25rem;
}
@media (max-width: 760px) {
    .se-pipeline-row { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
.se-pipe-card {
    position: relative;
    background: var(--se-bg);
    border: 1px solid var(--se-border);
    border-radius: 12px;
    padding: 0.78rem 0.85rem;
    transition: border-color 150ms ease, transform 150ms ease;
}
.se-pipe-card:hover {
    border-color: var(--se-accent-border);
    transform: translateY(-1px);
}
.se-pipe-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 0.4rem;
}
.se-pipe-icon {
    width: 26px;
    height: 26px;
    border-radius: 7px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    background: var(--se-accent-soft);
    color: var(--se-accent);
}
.se-pipe-icon svg { width: 15px; height: 15px; }
.se-pipe-num {
    font-family: var(--se-font-mono);
    font-size: 0.7rem;
    color: var(--se-text-muted);
    font-weight: 600;
}
.se-pipe-title {
    font-size: 0.88rem;
    font-weight: 650;
    color: var(--se-text);
    margin-bottom: 0.18rem;
}
.se-pipe-sub {
    font-size: 0.75rem;
    line-height: 1.45;
    color: var(--se-text-muted);
}
.se-hero-hint {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 0.5rem;
    padding: 0.62rem 0.88rem;
    border-radius: 10px;
    background: var(--se-surface-2);
    border: 1px dashed var(--se-border-strong);
    font-size: 0.81rem;
    color: var(--se-text-secondary);
}
.se-hero-hint strong { color: var(--se-text); }
.se-format-tag {
    font-family: var(--se-font-mono);
    font-size: 0.72rem;
    padding: 0.1rem 0.42rem;
    border-radius: 5px;
    background: var(--se-surface);
    border: 1px solid var(--se-border);
    color: var(--se-accent);
}

/* Task Header & Stepper */
.se-task-header {
    background: var(--se-surface);
    border: 1px solid var(--se-border);
    border-radius: 15px;
    padding: 1.2rem 1.35rem 1.1rem;
    margin-bottom: 0.9rem;
    box-shadow: var(--se-shadow-sm);
}
.se-task-top {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 1rem;
    flex-wrap: wrap;
}
.se-task-title {
    font-size: clamp(1.3rem, 2.5vw, 1.7rem);
    font-weight: 720;
    letter-spacing: -0.028em;
    color: var(--se-text);
    line-height: 1.25;
    margin: 0;
}
.se-task-badges {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 0.45rem;
    margin-top: 0.55rem;
}
.se-pill {
    display: inline-flex;
    align-items: center;
    gap: 0.36rem;
    padding: 0.22rem 0.62rem;
    border-radius: 999px;
    font-size: 0.75rem;
    font-weight: 600;
    border: 1px solid var(--se-border);
    background: var(--se-surface-2);
    color: var(--se-text-secondary);
    line-height: 1.3;
}
.se-pill-dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: currentColor;
}
.se-pill[data-tone="accent"] {
    background: var(--se-accent-soft);
    border-color: var(--se-accent-border);
    color: var(--se-accent);
}
.se-pill[data-tone="accent"].is-live .se-pill-dot {
    animation: se-pulse 1.6s infinite;
}
.se-pill[data-tone="teal"] {
    background: var(--se-teal-soft);
    border-color: rgba(13, 148, 136, 0.3);
    color: var(--se-teal);
}
.se-pill[data-tone="success"] {
    background: var(--se-success-soft);
    border-color: rgba(16, 185, 129, 0.3);
    color: var(--se-success);
}
.se-pill[data-tone="warning"] {
    background: var(--se-warning-soft);
    border-color: rgba(245, 158, 11, 0.34);
    color: var(--se-warning);
}
.se-pill[data-tone="danger"] {
    background: var(--se-danger-soft);
    border-color: rgba(239, 68, 68, 0.34);
    color: var(--se-danger);
}
.se-stepper {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 0.5rem;
    margin-top: 1rem;
    padding-top: 0.9rem;
    border-top: 1px solid var(--se-border);
}
@media (max-width: 700px) {
    .se-stepper { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
.se-step {
    display: flex;
    align-items: center;
    gap: 0.52rem;
    padding: 0.48rem 0.62rem;
    border-radius: 9px;
    border: 1px solid var(--se-border);
    background: var(--se-bg);
}
.se-step[data-state="done"] {
    border-color: rgba(16, 185, 129, 0.32);
    background: var(--se-success-soft);
}
.se-step[data-state="active"] {
    border-color: var(--se-accent-border);
    background: var(--se-accent-soft);
}
.se-step-badge {
    width: 22px;
    height: 22px;
    border-radius: 6px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    font-family: var(--se-font-mono);
    font-size: 0.7rem;
    font-weight: 700;
    flex-shrink: 0;
    background: var(--se-surface);
    border: 1px solid var(--se-border-strong);
    color: var(--se-text-muted);
}
.se-step[data-state="done"] .se-step-badge {
    background: var(--se-success);
    border-color: var(--se-success);
    color: var(--se-on-success, #FFFFFF);
}
.se-step[data-state="active"] .se-step-badge {
    background: var(--se-accent);
    border-color: var(--se-accent);
    color: var(--se-on-accent, #FFFFFF);
}
.se-step-badge svg { width: 13px; height: 13px; }
.se-step-name {
    font-size: 0.8rem;
    font-weight: 650;
    color: var(--se-text);
    line-height: 1.2;
}
.se-step-meta {
    font-size: 0.7rem;
    color: var(--se-text-muted);
    line-height: 1.2;
    margin-top: 0.1rem;
}

/* KPI Metric Strip */
.se-kpi-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(135px, 1fr));
    gap: 0.6rem;
    margin: 0.55rem 0 0.85rem;
}
.se-kpi-card {
    background: var(--se-surface);
    border: 1px solid var(--se-border);
    border-radius: 11px;
    padding: 0.68rem 0.85rem;
    box-shadow: var(--se-shadow-sm);
}
.se-kpi-label {
    font-size: 0.74rem;
    color: var(--se-text-muted);
    font-weight: 550;
    margin-bottom: 0.2rem;
}
.se-kpi-val {
    font-size: 1.15rem;
    font-weight: 720;
    letter-spacing: -0.02em;
    font-variant-numeric: tabular-nums;
    color: var(--se-text);
    line-height: 1.25;
}
.se-kpi-card[data-tone="accent"] .se-kpi-val { color: var(--se-accent); }
.se-kpi-card[data-tone="teal"] .se-kpi-val { color: var(--se-teal); }
.se-kpi-card[data-tone="success"] .se-kpi-val { color: var(--se-success); }
.se-kpi-card[data-tone="warning"] .se-kpi-val { color: var(--se-warning); }
.se-kpi-card[data-tone="danger"] .se-kpi-val { color: var(--se-danger); }

/* Section Header */
.se-sec-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.75rem;
    flex-wrap: wrap;
    padding: 0.65rem 0.9rem;
    border-radius: 11px;
    background: var(--se-surface);
    border: 1px solid var(--se-border);
    margin: 0.75rem 0 0.65rem;
    box-shadow: var(--se-shadow-sm);
}
.se-sec-left {
    display: flex;
    align-items: center;
    gap: 0.6rem;
}
.se-sec-ico {
    width: 28px;
    height: 28px;
    border-radius: 8px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    background: var(--se-accent-soft);
    color: var(--se-accent);
    flex-shrink: 0;
}
.se-sec-ico[data-tone="teal"] {
    background: var(--se-teal-soft);
    color: var(--se-teal);
}
.se-sec-ico svg { width: 16px; height: 16px; }
.se-sec-title {
    font-size: 0.94rem;
    font-weight: 680;
    color: var(--se-text);
    line-height: 1.25;
}
.se-sec-sub {
    font-size: 0.77rem;
    color: var(--se-text-muted);
    margin-top: 0.1rem;
}

/* Status Pills Strip */
.se-pills-row {
    display: flex;
    flex-wrap: wrap;
    gap: 0.42rem;
    margin: 0.35rem 0 0.65rem;
}

/* Build Phase List */
.se-phase-list {
    display: flex;
    flex-direction: column;
    gap: 0.38rem;
    margin: 0.6rem 0 0.9rem;
}
.se-phase-item {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.6rem;
    padding: 0.5rem 0.75rem;
    border-radius: 9px;
    background: var(--se-surface);
    border: 1px solid var(--se-border);
    font-size: 0.82rem;
}
.se-phase-name {
    font-weight: 600;
    color: var(--se-text);
}

/* ==================== 工作台视觉刷新 v3 ==================== */
/* 主色由蓝改青碧，并叠加双层光晕，让浅色底不再发闷 */
:root,
:root[data-se-theme="light"] {
    --se-accent: #0F9D8F;
    --se-accent-hover: #0B8578;
    --se-accent-soft: rgba(15, 157, 143, 0.10);
    --se-accent-border: rgba(15, 157, 143, 0.26);
    --se-teal: #0F9D8F;
    --se-teal-soft: rgba(15, 157, 143, 0.10);
    --se-ambient-top:
        radial-gradient(900px 380px at 18% -8%, rgba(34, 184, 207, 0.10), transparent 65%),
        radial-gradient(700px 340px at 92% 0%, rgba(15, 157, 143, 0.07), transparent 60%);
}
@media (prefers-color-scheme: dark) {
    :root:not([data-se-theme="light"]) {
        --se-accent: #14B8A6;
        --se-accent-hover: #2DD4BF;
        --se-accent-soft: rgba(20, 184, 166, 0.14);
        --se-accent-border: rgba(20, 184, 166, 0.32);
        --se-teal: #14B8A6;
        --se-ambient-top:
            radial-gradient(900px 380px at 18% -8%, rgba(34, 184, 207, 0.14), transparent 65%),
            radial-gradient(700px 340px at 92% 0%, rgba(20, 184, 166, 0.10), transparent 60%);
    }
}
:root[data-se-theme="dark"] {
    --se-accent: #14B8A6;
    --se-accent-hover: #2DD4BF;
    --se-accent-soft: rgba(20, 184, 166, 0.14);
    --se-accent-border: rgba(20, 184, 166, 0.32);
    --se-teal: #14B8A6;
    --se-ambient-top:
        radial-gradient(900px 380px at 18% -8%, rgba(34, 184, 207, 0.14), transparent 65%),
        radial-gradient(700px 340px at 92% 0%, rgba(20, 184, 166, 0.10), transparent 60%);
}

/* 四阶段：圆形节点 + 连接线 + 渐变已完成态 */
.se-stepper {
    gap: 0;
    padding-top: 0.35rem;
    border-top: none;
}
.se-step {
    flex-direction: column;
    align-items: center;
    text-align: center;
    gap: 0;
    padding: 0.3rem 0.25rem;
    border: none;
    background: transparent;
    position: relative;
}
.se-step::before {
    content: "";
    position: absolute;
    top: 19px;
    left: -50%;
    width: 100%;
    height: 2px;
    background: var(--se-border);
    z-index: 0;
}
.se-step:first-child::before { display: none; }
.se-step[data-state="done"]::before {
    background: linear-gradient(90deg, var(--se-accent), #22B8CF);
}
.se-step-badge {
    width: 38px;
    height: 38px;
    border-radius: 50%;
    font-size: 0.78rem;
    position: relative;
    z-index: 1;
    transition: box-shadow 0.2s ease;
}
.se-step[data-state="done"] .se-step-badge {
    background: linear-gradient(135deg, var(--se-accent), #22B8CF);
    border-color: transparent;
    box-shadow: 0 4px 10px rgba(15, 157, 143, 0.24);
}
.se-step[data-state="active"] .se-step-badge {
    background: var(--se-surface);
    border: 2px solid var(--se-accent);
    color: var(--se-accent);
    box-shadow: 0 0 0 5px rgba(15, 157, 143, 0.12);
}
.se-step > div { text-align: center; }
.se-step-name { margin-top: 0.55rem; font-size: 0.84rem; }
.se-step-meta { margin-top: 0.1rem; font-size: 0.74rem; color: var(--se-text-muted); }

/* 指标条：合并成一条分栏卡，用竖线分隔 */
.se-kpi-grid {
    display: flex;
    align-items: stretch;
    gap: 0;
    padding: 0.75rem 0.25rem;
    background: var(--se-surface);
    border: 1px solid var(--se-border);
    border-radius: 14px;
    box-shadow: var(--se-shadow-sm);
    margin: 0.55rem 0 0.85rem;
}
.se-kpi-card {
    flex: 1 1 0;
    min-width: 0;
    background: transparent;
    border: none;
    border-radius: 0;
    box-shadow: none;
    padding: 0.1rem 1rem;
    border-right: 1px solid var(--se-border);
}
.se-kpi-card:last-child { border-right: none; }
.se-kpi-val { font-size: 1.28rem; }

/* ==================== 工作台与观测面板 v4 ==================== */
.se-side-overview {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 0.45rem;
    margin: 0.65rem 0 0.35rem;
}
.se-side-stat {
    padding: 0.58rem 0.65rem;
    border: 1px solid var(--se-border);
    border-radius: 10px;
    background: var(--se-surface);
}
.se-side-stat-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.35rem;
    color: var(--se-text-muted);
    font-size: 0.69rem;
}
.se-side-stat strong {
    display: block;
    margin-top: 0.18rem;
    color: var(--se-text);
    font-size: 1.08rem;
    line-height: 1.1;
}
.se-side-stat[data-tone="accent"] strong { color: var(--se-accent); }
.se-side-stat[data-tone="warning"] strong { color: var(--se-warning); }
.se-side-stat-dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: currentColor;
}
[class*="st-key-history-entry-"] { gap: 0.15rem !important; }
.se-history-meta {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 0.4rem;
    padding: 0 0.55rem 0.32rem;
    font-size: 0.66rem;
    color: var(--se-text-muted);
}
.se-history-status {
    display: inline-flex;
    align-items: center;
    gap: 0.28rem;
    min-width: 0;
}
.se-history-status::before {
    content: "";
    width: 5px;
    height: 5px;
    flex: 0 0 auto;
    border-radius: 50%;
    background: currentColor;
}
.se-history-status[data-tone="accent"] { color: var(--se-accent); }
.se-history-status[data-tone="success"] { color: var(--se-success); }
.se-history-status[data-tone="warning"] { color: var(--se-warning); }
.se-history-status[data-tone="danger"] { color: var(--se-danger); }
.se-history-time { white-space: nowrap; font-variant-numeric: tabular-nums; }
.se-task-top > div:first-child { flex: 1 1 18rem; min-width: 0; }
.se-task-next {
    flex: 0 1 17rem;
    min-width: 13rem;
    padding: 0.68rem 0.8rem;
    border: 1px solid var(--se-border);
    border-radius: 11px;
    background: var(--se-bg);
}
.se-task-next-label {
    color: var(--se-text-muted);
    font-size: 0.67rem;
    font-weight: 650;
    letter-spacing: 0.06em;
}
.se-task-next strong {
    display: block;
    margin-top: 0.18rem;
    color: var(--se-text);
    font-size: 0.82rem;
}
.se-task-next p {
    margin: 0.2rem 0 0;
    color: var(--se-text-muted);
    font-size: 0.71rem;
    line-height: 1.45;
}
.se-task-next[data-tone="accent"] { border-color: var(--se-accent-border); background: var(--se-accent-soft); }
.se-task-next[data-tone="warning"] { border-color: rgba(245, 158, 11, 0.3); background: var(--se-warning-soft); }
.se-task-next[data-tone="danger"] { border-color: rgba(239, 68, 68, 0.3); background: var(--se-danger-soft); }
.se-task-next[data-tone="success"] { border-color: rgba(16, 185, 129, 0.3); background: var(--se-success-soft); }
.st-key-build-panel-body [role="tablist"] {
    gap: 0;
    overflow-x: auto;
    scrollbar-width: thin;
}
.st-key-build-panel-body [role="tab"] {
    flex: 0 0 auto;
    padding: 0.48rem 0.64rem;
    font-size: 0.78rem;
}
.st-key-build-panel-body .se-kpi-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 0.45rem;
    padding: 0;
    background: transparent;
    border: none;
    box-shadow: none;
}
.st-key-build-panel-body .se-kpi-card {
    padding: 0.62rem 0.68rem;
    border: 1px solid var(--se-border);
    border-radius: 10px;
    background: var(--se-surface);
}
.st-key-build-panel-body .se-kpi-card:last-child { border-right: 1px solid var(--se-border); }
.st-key-build-panel-body .se-kpi-val { font-size: 1rem; overflow-wrap: anywhere; }
.se-repair-list {
    list-style: none;
    padding: 0;
    margin: 0.45rem 0 0.8rem;
}
.se-repair-item {
    position: relative;
    display: grid;
    grid-template-columns: 28px minmax(0, 1fr);
    gap: 0.6rem;
    padding-bottom: 0.75rem;
}
.se-repair-item:not(:last-child)::before {
    content: "";
    position: absolute;
    left: 13px;
    top: 27px;
    bottom: 0;
    width: 1px;
    background: var(--se-border-strong);
}
.se-repair-marker {
    position: relative;
    z-index: 1;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 28px;
    height: 28px;
    border-radius: 50%;
    border: 1px solid var(--se-border-strong);
    background: var(--se-surface);
    color: var(--se-text-muted);
    font: 650 0.68rem var(--se-font-mono);
}
.se-repair-item[data-tone="success"] .se-repair-marker { color: var(--se-success); border-color: var(--se-success); }
.se-repair-item[data-tone="danger"] .se-repair-marker { color: var(--se-danger); border-color: var(--se-danger); }
.se-repair-item[data-tone="warning"] .se-repair-marker { color: var(--se-warning); border-color: var(--se-warning); }
.se-repair-card {
    min-width: 0;
    padding: 0.62rem 0.72rem;
    border: 1px solid var(--se-border);
    border-radius: 10px;
    background: var(--se-surface);
}
.se-repair-head {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 0.5rem;
}
.se-repair-head strong { color: var(--se-text); font-size: 0.8rem; }
.se-repair-detail {
    margin: 0.32rem 0 0;
    color: var(--se-text-secondary);
    font-size: 0.73rem;
    line-height: 1.45;
    overflow-wrap: anywhere;
}
.se-repair-files {
    margin-top: 0.4rem;
    color: var(--se-accent);
    font-size: 0.69rem;
    overflow-wrap: anywhere;
}
.se-repair-time {
    flex: 0 0 auto;
    color: var(--se-text-muted);
    font-size: 0.65rem;
    font-variant-numeric: tabular-nums;
}
@media (max-width: 700px) {
    .se-task-next { flex: 1 1 100%; min-width: 0; }
    .se-kpi-grid { flex-wrap: wrap; }
    .se-kpi-card { flex-basis: 42%; }
}
@media (prefers-reduced-motion: reduce) {
    .se-pill[data-tone="accent"].is-live .se-pill-dot { animation: none; }
}
</style>
<script>
(() => {
    __SE_THEME_HELPERS__
    try {
        paint(validMode(localStorage.getItem("se-agents.theme-mode")));
    } catch {
        paint(validMode(root.dataset.seThemeMode));
    }
})();
</script>
"""


_THEME_HELPERS = """
    const modes = __SE_THEME_MODES__;
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const root = document.documentElement;
    function validMode(mode) {
        return Object.hasOwn(modes, mode) ? mode : "system";
    }
    function paint(mode) {
        root.dataset.seTheme = mode === "system" ? (media.matches ? "dark" : "light") : mode;
        root.dataset.seThemeMode = mode;
        root.toggleAttribute("data-se-theme-variant", mode !== "system" && modes[mode] !== mode);
    }
"""


def _theme_helpers() -> str:
    modes = {"light": "light", "dark": "dark", "system": "system"}
    modes.update({name: theme.scheme for name, theme in THEMES.items()})
    return _THEME_HELPERS.replace("__SE_THEME_MODES__", dumps(modes))


def inject_theme_system() -> None:
    """Apply the saved theme before rendering the workbench and its widgets."""
    styles = _ICON_CSS + palette_css() + THEME_VARIANTS_CSS
    markup = _THEME_CSS.replace("</style>", styles + "</style>", 1)
    st.html(markup.replace("__SE_THEME_HELPERS__", _theme_helpers()), unsafe_allow_javascript=True)


def render_theme_switcher() -> None:
    """Render appearance options and themed swatches, synced with Streamlit."""
    gallery = "".join(
        f'<button type="button" class="se-theme-btn" data-theme-choice="{name}" aria-pressed="false">'
        f'<span class="se-theme-swatch" aria-hidden="true" '
        f'style="--preview-bg:{theme.background};--preview-accent:{theme.accent}">'
        f'{ICONS[name]}</span><span>{theme.label}</span></button>'
        for name, theme in THEMES.items()
    )
    markup = f"""
    <div class="se-theme-box" data-se-theme-switcher>
        <div class="se-theme-label">界面主题</div>
        <div class="se-theme-seg" role="group" aria-label="界面主题切换">
            <button type="button" class="se-theme-btn" data-theme-choice="light"
                    aria-pressed="false" title="浅色主题">
                {ICONS["sun"]}<span>浅色</span>
            </button>
            <button type="button" class="se-theme-btn" data-theme-choice="dark"
                    aria-pressed="false" title="深色主题">
                {ICONS["moon"]}<span>深色</span>
            </button>
            <button type="button" class="se-theme-btn" data-theme-choice="system"
                    aria-pressed="true" title="跟随系统">
                {ICONS["monitor"]}<span>系统</span>
            </button>
        </div>
        <div class="se-theme-gallery" role="group" aria-label="特色主题">{gallery}</div>
    </div>
    <script>
    (() => {{
        const STORAGE_KEY = "se-agents.theme-mode";
        const MAP_STREAMLIT = {{ light: "Light", dark: "Dark", system: "System" }};
        {_theme_helpers()}

        function getMode() {{
            try {{
                const saved = localStorage.getItem(STORAGE_KEY);
                return validMode(saved);
            }} catch {{
                return validMode(root.dataset.seThemeMode);
            }}
        }}

        function paintButtons(mode) {{
            document.querySelectorAll("[data-se-theme-switcher] [data-theme-choice]").forEach(btn => {{
                btn.setAttribute("aria-pressed", String(btn.dataset.themeChoice === mode));
            }});
        }}

        function syncStreamlitNative(mode) {{
            const target = MAP_STREAMLIT[modes[mode]];
            const itemSelector = `[data-testid="stMainMenuItem-theme-${{target}}"]`;
            const existing = document.querySelector(itemSelector);
            if (existing) {{
                if (existing.getAttribute("aria-checked") !== "true") existing.click();
                return;
            }}
            const menuBtn = document.querySelector('[data-testid="stMainMenuButton"]');
            if (!menuBtn) return;
            root.setAttribute("data-se-theme-syncing", "1");
            menuBtn.click();
            let tries = 0;
            const timer = setInterval(() => {{
                tries += 1;
                const item = document.querySelector(itemSelector);
                if (item) {{
                    clearInterval(timer);
                    if (item.getAttribute("aria-checked") !== "true") item.click();
                    setTimeout(() => {{
                        if (document.querySelector('[data-testid="stMainMenuPopover"]')) {{
                            menuBtn.click();
                        }}
                        root.removeAttribute("data-se-theme-syncing");
                    }}, 30);
                }} else if (tries > 15) {{
                    clearInterval(timer);
                    root.removeAttribute("data-se-theme-syncing");
                }}
            }}, 20);
        }}

        function applyMode(mode, syncNative = true) {{
            try {{ localStorage.setItem(STORAGE_KEY, mode); }} catch {{}}
            paint(mode);
            paintButtons(mode);
            if (syncNative) syncStreamlitNative(mode);
        }}

        const ctrl = window.__seThemeController ??= {{}};
        if (!ctrl.bound) {{
            ctrl.bound = true;
            if (media) {{
                const onSystemChange = () => {{
                    if (getMode() === "system") {{
                        paint("system");
                    }}
                }};
                if (media.addEventListener) media.addEventListener("change", onSystemChange);
                else if (media.addListener) media.addListener(onSystemChange);
            }}
            document.addEventListener("click", event => {{
                const btn = event.target.closest("[data-se-theme-switcher] [data-theme-choice]");
                if (!btn) return;
                applyMode(btn.dataset.themeChoice, true);
            }});
        }}

        const initial = getMode();
        paint(initial);
        paintButtons(initial);
        const target = MAP_STREAMLIT[modes[initial]];
        const nativeActive = document.querySelector(
            `[data-testid="stMainMenuItem-theme-${{target}}"][aria-checked="true"]`
        );
        if (!nativeActive && !ctrl.initialSynced) {{
            ctrl.initialSynced = true;
            setTimeout(() => syncStreamlitNative(getMode()), 120);
        }}
    }})();
    </script>
    """
    st.html(markup, unsafe_allow_javascript=True)


def render_sidebar_brand() -> None:
    """Render the SE-Agents brand header at the top of the sidebar."""
    st.html(
        f"""
        <div class="se-sidebar-brand">
            <div class="se-sidebar-brand-logo">{LOGO_SVG}</div>
            <div>
                <div class="se-sidebar-brand-title">SE-Agents</div>
                <div class="se-sidebar-brand-sub">软件工程设计工作台</div>
            </div>
        </div>
        """
    )


def render_sidebar_section_label(title: str, count: int | None = None) -> None:
    """Render a tracked section divider inside the sidebar."""
    badge = f'<span class="se-sidebar-count">{count}</span>' if count is not None else ""
    st.html(
        f"""
        <div class="se-sidebar-section">
            <span>{escape(title)}</span>
            {badge}
        </div>
        """
    )


def render_sidebar_overview(tasks: list[dict]) -> None:
    running = sum(task.get("status") in {"queued", "running"} for task in tasks)
    attention = sum(
        task.get("status") in {"waiting_input", "partial", "failed", "interrupted"}
        for task in tasks
    )
    st.html(
        f"""
        <div class="se-side-overview" aria-label="任务运行概览">
            <div class="se-side-stat" data-tone="accent">
                <div class="se-side-stat-top"><span>正在推进</span><i class="se-side-stat-dot"></i></div>
                <strong>{running}</strong>
            </div>
            <div class="se-side-stat" data-tone="warning">
                <div class="se-side-stat-top"><span>需要关注</span><i class="se-side-stat-dot"></i></div>
                <strong>{attention}</strong>
            </div>
        </div>
        """
    )


def render_sidebar_task_meta(status: str, status_label: str, time_label: str) -> None:
    tone = {
        "running": "accent",
        "queued": "accent",
        "completed": "success",
        "waiting_input": "warning",
        "partial": "warning",
        "interrupted": "warning",
        "failed": "danger",
    }.get(status, "default")
    st.html(
        f"""
        <div class="se-history-meta">
            <span class="se-history-status" data-tone="{tone}">{escape(status_label)}</span>
            <span class="se-history-time">{escape(time_label)}</span>
        </div>
        """
    )


def render_welcome_hero(model_name: str | None) -> None:
    """Render the welcome hero card and 4-stage pipeline overview for new tasks."""
    if model_name:
        pill = (
            f'<span class="se-model-pill is-online">'
            f'{ICONS["cpu"]}<span>就绪 · {escape(model_name)}</span></span>'
        )
    else:
        pill = (
            f'<span class="se-model-pill is-offline">'
            f'{ICONS["cpu"]}<span>未配置模型接口</span></span>'
        )

    stages = [
        ("01", "idea", "用户想法", "自然语言描述或导入已有设计规格"),
        ("02", "deliberate", "项目方案", "多角色发散论证、交叉评估与需求基线"),
        ("03", "orchestrate", "技术编排", "架构设计、任务拆解、依赖图与甘特排期"),
        ("04", "build", "项目构建", "生成源码、测试与启动说明，支持本机验收"),
    ]
    cards = "".join(
        f"""
        <div class="se-pipe-card">
            <div class="se-pipe-head">
                <span class="se-pipe-icon">{ICONS[icon]}</span>
                <span class="se-pipe-num">{num}</span>
            </div>
            <div class="se-pipe-title">{title}</div>
            <div class="se-pipe-sub">{desc}</div>
        </div>
        """
        for num, icon, title, desc in stages
    )

    st.html(
        f"""
        <section class="se-hero">
            <div class="se-hero-inner">
                <div class="se-hero-top">
                    <div class="se-hero-brand">
                        <div class="se-hero-logo">{LOGO_SVG}</div>
                        <div class="se-hero-eyebrow">MULTI-AGENT WORKBENCH</div>
                    </div>
                    {pill}
                </div>
                <h1 class="se-hero-title">软件工程工作流</h1>
                <p class="se-hero-desc">
                    从一句软件想法出发，多角色智能体协作完成方案论证、需求规格确认、技术架构编排，并直接构建可运行的工程项目。
                </p>
                <div class="se-pipeline-row">{cards}</div>
                <div class="se-hero-hint">
                    <strong>使用提示：</strong>
                    <span>点击下方输入框左侧「＋」可附带设计规格文档，支持</span>
                    <span class="se-format-tag">.md</span>
                    <span class="se-format-tag">.txt</span>
                    <span class="se-format-tag">.json</span>
                    <span>格式，或直接在侧边栏展开「更多设置」调整并行任务数。</span>
                </div>
            </div>
        </section>
        """
    )


def _pipeline_states(run: dict, board) -> list[tuple[str, str, str]]:
    """Compute display states ('done' | 'active' | 'pending') for the 4 high-level stages."""
    stage = run.get("stage", "")
    is_build = bool(board.project_build)
    has_result = bool(board.project_result)
    eng = board.engineering
    has_plan = bool(eng and eng.plan)
    has_design = bool(eng and eng.design)
    has_report = bool(board.technical_report or board.proposal)

    if is_build:
        return [
            ("done", "已完成"),
            ("done", "已确认"),
            ("done", "已编排"),
            ("done" if has_result and run.get("status") == "completed" else "active",
             "已交付" if has_result else "构建中"),
        ]

    if has_plan or stage in {
        "engineering_design", "design_confirm", "task_decompose",
        "plan_review", "plan_repair", "plan_confirm", "orchestrate", "task_execute", "task_review", "task_update",
    }:
        step3_state = "done" if (eng and eng.plan_approval and run.get("status") == "completed") else "active"
        step3_meta = "可执行构建" if step3_state == "done" else ("拆解与排期" if has_plan else "设计规格")
        return [
            ("done", "已提交"),
            ("done", "已确认"),
            (step3_state, step3_meta),
            ("pending", "待确认后构建"),
        ]

    if has_design or has_report or stage not in {"", "input", "frame"}:
        step2_state = "done" if (eng and eng.requirements_approval) else "active"
        step2_meta = "基线已确认" if step2_state == "done" else "论证与评审"
        return [
            ("done", "已提交"),
            (step2_state, step2_meta),
            ("pending", "待进入"),
            ("pending", "待进入"),
        ]

    return [
        ("active", "理解需求"),
        ("pending", "待进入"),
        ("pending", "待进入"),
        ("pending", "待进入"),
    ]


def _task_next_action(run: dict, board) -> tuple[str, str, str]:
    status = run.get("status", "queued")
    if status == "running":
        return "等待当前阶段完成", "可在观测面板查看实时进度，必要时停止任务。", "accent"
    if status == "waiting_input":
        return "处理待确认事项", "回到对话区核对问题并回复，流程将从检查点继续。", "warning"
    if status == "partial":
        return "检查已保存的部分结果", "确认预算或待处理项后，可继续执行剩余阶段。", "warning"
    if status in {"failed", "interrupted"}:
        return "查看原因并恢复任务", "先在观测面板查看通俗诊断，再选择重试或调整上限。", "danger"
    if status in {"cancelled", "queued"}:
        return "继续当前任务", "已保留当前检查点，可从主工作区恢复执行。", "warning"
    if board.project_result:
        return "检查并下载交付物", "前往交付中心获取源码、技术报告和验收记录。", "success"
    if board.project_build:
        return "查看构建与验收结果", "在项目构建产物中检查文件和验收日志。", "accent"
    return "审阅当前方案", "确认需求与技术方案后，可继续任务编排或项目构建。", "success"


def render_task_header(run: dict, board, config, status_label: str) -> None:
    """Render the active task header card with telemetry pills and a 4-stage stepper."""
    raw_status = run.get("status", "queued")
    tone_map = {
        "running": "accent",
        "waiting_input": "warning",
        "completed": "success",
        "partial": "teal",
        "failed": "danger",
        "cancelled": "default",
        "interrupted": "warning",
        "queued": "default",
    }
    tone = tone_map.get(raw_status, "default")
    live_cls = " is-live" if raw_status == "running" else ""
    model_label = "历史模拟记录" if config.mode == "mock" else config.model

    elapsed = run.get("elapsed") or 0
    elapsed_badge = ""
    if elapsed >= 1:
        mins, secs = divmod(int(elapsed), 60)
        text = f"{mins}分{secs}秒" if mins else f"{secs}秒"
        elapsed_badge = f'<span class="se-pill">累计 {escape(text)}</span>'

    next_title, next_detail, next_tone = _task_next_action(run, board)
    stage_titles = ["用户想法", "项目方案", "技术编排", "项目构建"]
    states = _pipeline_states(run, board)
    steps_html = ""
    for idx, (title, (state, meta)) in enumerate(zip(stage_titles, states), 1):
        badge_content = ICONS["check"] if state == "done" else f"0{idx}"
        steps_html += f"""
        <div class="se-step" data-state="{state}">
            <span class="se-step-badge">{badge_content}</span>
            <div>
                <div class="se-step-name">{title}</div>
                <div class="se-step-meta">{escape(meta)}</div>
            </div>
        </div>
        """

    st.html(
        f"""
        <section class="se-task-header">
            <div class="se-task-top">
                <div>
                    <h1 class="se-task-title">{escape(run["name"])}</h1>
                    <div class="se-task-badges">
                        <span class="se-pill{live_cls}" data-tone="{tone}">
                            <span class="se-pill-dot"></span>
                            <span>{escape(status_label)}</span>
                        </span>
                        <span class="se-pill">{escape(model_label)}</span>
                        {elapsed_badge}
                    </div>
                </div>
                <div class="se-task-next" data-tone="{next_tone}">
                    <div class="se-task-next-label">下一步</div>
                    <strong>{escape(next_title)}</strong>
                    <p>{escape(next_detail)}</p>
                </div>
            </div>
            <div class="se-stepper">{steps_html}</div>
        </section>
        """
    )


def render_metric_strip(items: list[tuple[str, str, str]]) -> None:
    """Render a compact horizontal KPI card strip."""
    cards = "".join(
        f"""
        <div class="se-kpi-card" data-tone="{escape(tone)}">
            <div class="se-kpi-label">{escape(label)}</div>
            <div class="se-kpi-val">{escape(value)}</div>
        </div>
        """
        for label, value, tone in items
    )
    st.html(f'<div class="se-kpi-grid">{cards}</div>')


def render_section_header(
    icon_name: str,
    title: str,
    subtitle: str = "",
    badge: str = "",
    tone: str = "accent",
) -> None:
    """Render a sleek section banner with a custom SVG icon and optional status badge."""
    icon_svg = ICONS.get(icon_name, ICONS["layers"])
    sub_html = f'<div class="se-sec-sub">{escape(subtitle)}</div>' if subtitle else ""
    badge_html = (
        f'<span class="se-pill" data-tone="{escape(tone)}">{escape(badge)}</span>'
        if badge else ""
    )
    st.html(
        f"""
        <div class="se-sec-head">
            <div class="se-sec-left">
                <span class="se-sec-ico" data-tone="{escape(tone)}">{icon_svg}</span>
                <div>
                    <div class="se-sec-title">{escape(title)}</div>
                    {sub_html}
                </div>
            </div>
            {badge_html}
        </div>
        """
    )


def render_status_pills(items: list[tuple[str, str, str]]) -> None:
    """Render a compact row of semantic status pills: (label, value, tone)."""
    pills = "".join(
        f'<span class="se-pill" data-tone="{escape(tone)}">'
        f'<span class="se-pill-dot"></span>'
        f'<span>{escape(label)} {escape(value)}</span></span>'
        for label, value, tone in items
    )
    st.html(f'<div class="se-pills-row">{pills}</div>')


def render_phase_list(phases: list[dict]) -> None:
    """Render a clean visual list of build phases with semantic status badges."""
    rows = ""
    for phase in phases:
        state = str(phase.get("状态", "—"))
        tone = "default"
        if state in {"已完成", "已写入", "通过", "已执行"}:
            tone = "success"
        elif state in {"进行中", "正在停止"}:
            tone = "accent"
        elif state in {"等待你决定", "等你决定", "有待处理项", "部分结果"}:
            tone = "warning"
        elif state in {"执行失败", "已中断"}:
            tone = "danger"
        rows += f"""
        <div class="se-phase-item">
            <span class="se-phase-name">{escape(str(phase.get("阶段", "")))}</span>
            <span class="se-pill" data-tone="{tone}">
                <span class="se-pill-dot"></span>
                <span>{escape(state)}</span>
            </span>
        </div>
        """
    st.html(f'<div class="se-phase-list">{rows}</div>')


def render_repair_timeline(rows: list[dict]) -> None:
    items = []
    for index, row in enumerate(rows, 1):
        files = row.get("files") or []
        files_html = (
            f'<div class="se-repair-files">本轮修订：{escape("、".join(files))}</div>'
            if files else ""
        )
        items.append(
            f"""
            <li class="se-repair-item" data-tone="{escape(row.get('tone', 'default'))}">
                <span class="se-repair-marker">{index:02d}</span>
                <div class="se-repair-card">
                    <div class="se-repair-head">
                        <strong>{escape(row['title'])}</strong>
                        <span class="se-repair-time">{escape(row.get('time', ''))}</span>
                    </div>
                    <p class="se-repair-detail">{escape(row.get('detail', ''))}</p>
                    {files_html}
                </div>
            </li>
            """
        )
    st.html(f'<ol class="se-repair-list">{"".join(items)}</ol>')
