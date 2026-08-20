"""Content-aware pipeline routing — organic fusion, not feature stacking.

Instead of users knowing engine names ("markie", "hyperframes", "edge-tts"...),
the router analyzes content and picks the optimal backend chain automatically:

    route = Router.analyze(content)
    route.render_engine   # → "markie" (LaTeX detected + no Chrome)
    route.tts_backend     # → "edge" (Chinese detected, default)

Design principle: ONE decision point. Content in → optimal pipeline out.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, field
from enum import Enum


class Budget(str, Enum):
    DRAFT = "draft"      # Fast, cheap, local-only
    STANDARD = "standard"  # Good quality, reasonable cost
    PUBLISH = "publish"  # Best quality, cost no object


@dataclass
class ContentProfile:
    """Fingerprint of input content — drives all routing decisions."""

    # Basic
    is_markdown: bool = False
    is_html: bool = False
    is_svg: bool = False
    is_plain_text: bool = True

    # Math education signals
    has_latex: bool = False
    has_mermaid: bool = False
    has_math_keywords: bool = False

    # Language
    lang: str = "auto"  # "zh", "en", "mixed", "auto"

    # Structural
    char_count: int = 0
    line_count: int = 0


@dataclass
class Route:
    """Optimal pipeline configuration for a given content + environment."""

    # ── Content analysis ──
    profile: ContentProfile = field(default_factory=ContentProfile)

    # ── Stage overrides (None = use default) ──
    ingest_backend: str | None = None     # trafilatura, pdfplumber, mineru
    compose_style: str = "explainer"      # interview, tutorial, explainer, debate
    tts_backend: str = "edge"             # edge, azure, cosyvoice
    render_engine: str = "default"        # default, hyperframes, markie, resvg, html-video-templates
    render_theme: str = "solarized_light"  # for markie engine
    publish_target: str = "local"         # local, cloudflared, wechat

    # ── Metadata ──
    budget: Budget = Budget.STANDARD
    reason: str = ""  # Human-readable explanation of routing choices


# ── Language detection patterns ──

_CJK_RANGE = re.compile(r"[\u4e00-\u9fff]")
_EN_WORD = re.compile(r"\b[a-zA-Z]{2,}\b")


def _detect_lang(text: str) -> str:
    """Simple CJK vs English detection."""
    cjk = len(_CJK_RANGE.findall(text))
    en = len(_EN_WORD.findall(text[:3000]))
    if cjk > en * 2:
        return "zh"
    if en > cjk * 2:
        return "en"
    if cjk > 0 and en > 0:
        return "mixed"
    return "en"


# ── Content analysis ──

def analyze_content(text: str) -> ContentProfile:
    """Build a content fingerprint for routing decisions."""
    p = ContentProfile()

    # Detect format
    p.is_markdown = bool(re.search(r"^#{1,6}\s", text, re.MULTILINE))
    p.is_html = bool(re.search(r"<!DOCTYPE|<html|<body|<div\b", text, re.IGNORECASE))
    p.is_svg = bool(re.search(r"<svg\b", text, re.IGNORECASE))
    p.is_plain_text = not (p.is_markdown or p.is_html or p.is_svg)

    # Math signals
    p.has_latex = bool(re.search(r"\$\$|\$[^$]+\$|\\frac|\\sqrt|\\sum|\\int", text))
    p.has_mermaid = bool(re.search(r"```mermaid", text))
    p.has_math_keywords = bool(re.search(
        r"(椭圆|双曲线|抛物线|圆锥曲线|方程|函数|导数|积分|几何|向量|"
        r"ellipse|hyperbola|parabola|conic|equation|derivative|integral)",
        text, re.IGNORECASE
    ))

    # Language
    p.lang = _detect_lang(text)

    # Stats
    p.char_count = len(text)
    p.line_count = text.count("\n") + 1

    return p


# ── Environment detection ──

def _has_chrome() -> bool:
    """Check if Playwright + Chrome are available."""
    try:
        from playwright.sync_api import sync_playwright
        return True
    except ImportError:
        return False


def _has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None


def _has_markiecli() -> bool:
    return shutil.which("markiecli") is not None


def _has_resvg() -> bool:
    return shutil.which("resvg") is not None


# ── Router ──

class Router:
    """Content-aware pipeline routing.

    Usage:
        route = Router.route(content, budget=Budget.PUBLISH)
        # → render_engine="hyperframes", tts_backend="azure", ...

    The user never needs to know engine names. The router picks based on:
      1. Content type (markdown? LaTeX math? SVG?)
      2. Available engines (Chrome installed? markiecli on PATH?)
      3. Quality budget (draft=fast, publish=best)
    """

    @staticmethod
    def route(
        content: str | ContentProfile,
        budget: Budget = Budget.STANDARD,
        prefer: str | None = None,  # Optional user override for render engine
    ) -> Route:
        """Determine optimal pipeline config for the given content."""

        if isinstance(content, ContentProfile):
            profile = content
        else:
            profile = analyze_content(content)

        route = Route(profile=profile, budget=budget)
        reasons: list[str] = []

        # ── Render engine selection ──

        if prefer:
            route.render_engine = prefer
            reasons.append(f"user preference: {prefer}")
        elif profile.has_latex and _has_markiecli():
            route.render_engine = "markie"
            route.render_theme = "solarized_dark"
            reasons.append("LaTeX math → markiecli (native math rendering)")
        elif profile.is_markdown and _has_markiecli():
            route.render_engine = "markie"
            reasons.append("Markdown → markiecli (browser-free)")
        elif profile.is_svg and _has_resvg():
            route.render_engine = "resvg"
            reasons.append("SVG → resvg (browser-free)")
        elif budget == Budget.PUBLISH and _has_chrome():
            route.render_engine = "hyperframes"
            reasons.append("publish quality → hyperframes (30fps animation)")
        elif _has_chrome():
            route.render_engine = "default"
            reasons.append("HTML → Playwright (default)")
        elif _has_resvg():
            route.render_engine = "resvg"
            reasons.append("no Chrome → resvg fallback")
        else:
            route.render_engine = "markie" if _has_markiecli() else "default"
            reasons.append("best available")

        # ── TTS backend ──

        if budget == Budget.PUBLISH and _has_azure():
            route.tts_backend = "azure"
            reasons.append("publish → Azure TTS")
        elif profile.lang in ("zh", "mixed"):
            route.tts_backend = "edge"
            reasons.append(f"Chinese ({profile.lang}) → edge-tts")
        else:
            route.tts_backend = "edge"
            reasons.append("default → edge-tts")

        # ── Compose style ──

        if profile.has_math_keywords:
            route.compose_style = "tutorial"
            reasons.append("math content → tutorial style")
        elif profile.char_count < 500:
            route.compose_style = "explainer"
            reasons.append("short content → explainer style")
        else:
            route.compose_style = "interview"
            reasons.append("long content → interview style")

        # ── Publish target ──

        if budget == Budget.PUBLISH:
            route.publish_target = "cloudflared"
        else:
            route.publish_target = "local"

        route.reason = "; ".join(reasons)
        return route

    @staticmethod
    def engines_report() -> dict:
        """Report on which render engines are available."""
        return {
            "default": _has_chrome(),
            "hyperframes": _has_chrome(),
            "html-video-templates": _has_chrome(),
            "markie": _has_markiecli(),
            "resvg": _has_resvg(),
            "chrome_available": _has_chrome(),
            "ffmpeg_available": _has_ffmpeg(),
        }


def _has_azure() -> bool:
    return bool(
        __import__("os").environ.get("AZURE_SPEECH_KEY")
        and __import__("os").environ.get("AZURE_SPEECH_REGION")
    )
