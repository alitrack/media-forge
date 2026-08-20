"""MarkieCli render engine — Markdown → PNG without browser.

Uses MarkieCli (https://github.com/lsj5031/MarkieCli), a pure-Rust Markdown
renderer that produces PNG/SVG/PDF with Mermaid diagrams and LaTeX math support.
Zero browser dependency, single 16MB binary.

Register as:  "markie"
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import ClassVar

from mediaforge.render.base import RenderEngine, register_engine


class MarkieEngine:
    """Render Markdown scripts/images as PNG via MarkieCli (no Chrome)."""

    name: ClassVar[str] = "markie"

    def __init__(self, **kwargs):
        self._theme = kwargs.pop("theme", "solarized_light")
        self._width = kwargs.pop("width", 1200)
        self._png_scale = kwargs.pop("png_scale", 2.0)

    def render(
        self,
        script,
        audio_path: str,
        output_path: str,
        **kwargs,
    ) -> str:
        """Render markdown content to a PNG image.

        If audio_path is provided, combine image + audio into a video via ffmpeg.
        """
        theme = kwargs.pop("theme", self._theme)
        width = kwargs.pop("width", self._width)
        png_scale = kwargs.pop("png_scale", self._png_scale)

        # Extract markdown from script
        md_text = self._extract_markdown(script)

        with tempfile.NamedTemporaryFile(
            mode="w", suffix=".md", delete=False, encoding="utf-8"
        ) as f:
            f.write(md_text)
            md_path = f.name

        try:
            # Determine output: PNG if image, MP4 if audio provided
            out_path = Path(output_path)
            if out_path.suffix.lower() in (".mp4",):
                png_path = out_path.with_suffix(".png")
            else:
                png_path = out_path

            # Render markdown → PNG via MarkieCli
            cmd = [
                "markiecli",
                md_path,
                "-o", str(png_path),
                "-t", theme,
                "-w", str(width),
                "--png-scale", str(png_scale),
            ]
            subprocess.run(cmd, capture_output=True, check=True, text=True)

            # If audio provided, composite into video
            if audio_path and Path(audio_path).exists():
                self._composite_video(str(png_path), audio_path, str(out_path))
                Path(png_path).unlink(missing_ok=True)
                return str(out_path)

            return str(png_path)

        finally:
            Path(md_path).unlink(missing_ok=True)

    @staticmethod
    def _extract_markdown(script) -> str:
        """Extract plain markdown from various script formats."""
        # Script object with segments
        if hasattr(script, "segments"):
            lines = []
            for seg in script.segments:
                speaker = getattr(seg, "speaker", "")
                text = getattr(seg, "text", str(seg))
                if speaker:
                    lines.append(f"## {speaker}\n\n{text}\n")
                else:
                    lines.append(f"{text}\n")
            return "\n".join(lines)

        # Dict/list with text/content keys
        if isinstance(script, dict):
            if "segments" in script:
                return MarkieEngine._extract_markdown(script["segments"])
            return script.get("content", script.get("text", str(script)))

        if isinstance(script, list):
            return MarkieEngine._extract_markdown({"segments": script})

        # Raw string
        return str(script)

    @staticmethod
    def _composite_video(image_path: str, audio_path: str, output_path: str) -> None:
        """Combine a static image + audio into a video via ffmpeg."""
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
        """Check if markiecli binary is on PATH."""
        return shutil.which("markiecli") is not None


register_engine(MarkieEngine)
