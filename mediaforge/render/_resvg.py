"""resvg render engine — SVG → PNG without browser.

Uses the resvg CLI (Rust SVG renderer backed by tiny-skia) to convert
SVG content to high-quality PNG images. Zero browser dependency.

For full HTML→PNG without a browser, future backends:
  - Takumi (Rust, next/og-compatible, JSX/HTML→PNG/GIF/APNG)
  - hyper_render (Blitz/Stylo, HTML→PNG/PDF)

Register as:  "resvg"
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import ClassVar

from mediaforge.render.base import RenderEngine, register_engine


class ResvgEngine:
    """Render SVG content/images as PNG via resvg (no Chrome)."""

    name: ClassVar[str] = "resvg"

    def __init__(self, **kwargs):
        self._width = kwargs.pop("width", 1200)
        self._scale = kwargs.pop("scale", 2.0)

    def render(
        self,
        script,
        audio_path: str,
        output_path: str,
        **kwargs,
    ) -> str:
        """Render SVG content to a PNG image. Combines with audio if provided."""
        width = kwargs.pop("width", self._width)
        scale = kwargs.pop("scale", self._scale)

        svg_text = self._extract_svg(script)

        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".svg", delete=False, encoding="utf-8"
        ) as f:
            f.write(svg_text)
            svg_path = f.name

        try:
            out_path = Path(output_path)
            if out_path.suffix.lower() in (".mp4",):
                png_path = out_path.with_suffix(".png")
            else:
                png_path = out_path

            cmd = [
                "resvg",
                "--width", str(width),
                "--zoom", str(scale),
                svg_path,
                str(png_path),
            ]
            subprocess.run(cmd, capture_output=True, check=True, text=True)

            if audio_path and Path(audio_path).exists():
                self._composite_video(str(png_path), audio_path, str(out_path))
                Path(png_path).unlink(missing_ok=True)
                return str(out_path)

            return str(png_path)

        finally:
            Path(svg_path).unlink(missing_ok=True)

    @staticmethod
    def _extract_svg(script) -> str:
        """Extract SVG content from various script formats."""
        if isinstance(script, str):
            return script
        if isinstance(script, dict):
            return script.get("svg", script.get("content", script.get("text", "")))
        if hasattr(script, "segments"):
            texts = []
            for seg in script.segments:
                t = getattr(seg, "text", str(seg))
                if isinstance(t, str) and "<svg" in t:
                    return t
                texts.append(str(t))
            # Wrap text content in a simple SVG
            return ResvgEngine._text_to_svg("\n".join(texts))
        return str(script)

    @staticmethod
    def _text_to_svg(text: str, width: int = 1200) -> str:
        """Wrap plain text in a minimal SVG for rendering."""
        lines = text.split("\n")
        line_height = 28
        height = max(200, len(lines) * line_height + 80)
        svg_lines = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">',
            '  <rect width="100%" height="100%" fill="#1a1a2e"/>',
        ]
        for i, line in enumerate(lines[:60]):
            escaped = line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            y = 40 + i * line_height
            svg_lines.append(
                f'  <text x="20" y="{y}" fill="#e0e0e0" '
                f'font-family="monospace" font-size="16">{escaped}</text>'
            )
        svg_lines.append("</svg>")
        return "\n".join(svg_lines)

    @staticmethod
    def _composite_video(image_path: str, audio_path: str, output_path: str) -> None:
        """Combine image + audio into video via ffmpeg."""
        subprocess.run(
            [
                "ffmpeg", "-y",
                "-loop", "1",
                "-i", image_path,
                "-i", audio_path,
                "-c:v", "libx264",
                "-preset", "medium",
                "-crf", "18",
                "-pix_fmt", "yuv420p",
                "-shortest",
                output_path,
            ],
            capture_output=True,
            check=True,
        )

    @classmethod
    def available(cls) -> bool:
        return shutil.which("resvg") is not None


register_engine(ResvgEngine)
