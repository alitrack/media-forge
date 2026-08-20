"""MediaForge Pipeline — single entry point for all content-to-media conversion.

Organic fusion: the pipeline auto-detects content type and routes to the
optimal backend chain. The user says "turn this into a video" — the pipeline
handles everything else.

Usage:
    pipe = Pipeline()
    result = pipe.run("https://example.com/article")
    # → result.video_path, result.audio_path, result.html_path (if math)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from mediaforge.router import Router, Route, Budget, ContentProfile, analyze_content
from mediaforge.types import Source, SourceType


@dataclass
class PipelineResult:
    """Output from a pipeline run — can contain multiple media types."""

    # Primary outputs
    video_path: Optional[str] = None
    audio_path: Optional[str] = None
    html_path: Optional[str] = None   # Interactive math lesson pages
    image_path: Optional[str] = None  # Static PNG/SVG

    # Metadata
    route: Optional[Route] = None
    profile: Optional[ContentProfile] = None
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0

    @property
    def has_media(self) -> bool:
        return bool(self.video_path or self.audio_path or self.html_path or self.image_path)


class Pipeline:
    """Unified content → media pipeline with auto-routing.

    All five stages (Ingest → Compose → Synthesize → Render → Publish)
    are orchestrated through a single entry point. Content analysis
    determines the optimal backend chain.
    """

    def __init__(self, budget: Budget = Budget.STANDARD):
        self.budget = budget

    def run(
        self,
        content: str,
        output_dir: str = "/tmp/mediaforge",
        prefer_render: Optional[str] = None,
    ) -> PipelineResult:
        """Convert content to media — auto-selects the best pipeline.

        Args:
            content: URL, file path, or raw text/markdown
            output_dir: Where to save output files
            prefer_render: Force a specific render engine (bypass routing)

        Returns:
            PipelineResult with paths to generated media
        """
        result = PipelineResult()

        # 1. Ingest — determine what we have
        source = self._resolve_source(content)
        from mediaforge.ingest import Ingester
        ingester = Ingester()
        ingested = ingester.ingest([source])
        text = ingested.content

        # 2. Analyze & route
        profile = analyze_content(text)
        route = Router.route(profile, budget=self.budget, prefer=prefer_render)
        result.profile = profile
        result.route = route

        # 3. Compose — LLM generates script
        from mediaforge.compose import Composer
        from mediaforge.types import ContentStyle

        composer = Composer()
        style_map = {
            "interview": ContentStyle.INTERVIEW,
            "tutorial": ContentStyle.TUTORIAL,
            "explainer": ContentStyle.EXPLAINER,
            "debate": ContentStyle.DEBATE,
        }
        script = composer.compose(
            text,
            style=style_map.get(route.compose_style, ContentStyle.EXPLAINER),
        )

        # 4. Synthesize — TTS generates audio
        from mediaforge.synthesize import Synthesizer

        audio_output = str(Path(output_dir) / "output.mp3")
        Path(output_dir).mkdir(parents=True, exist_ok=True)
        synth = Synthesizer(backend=route.tts_backend)
        synth.synthesize(script, audio_output)
        result.audio_path = audio_output

        # 5. Render — choose engine
        from mediaforge.render import get_render_engine

        video_output = str(Path(output_dir) / "output.mp4")
        try:
            engine_kwargs = {}
            if route.render_engine == "markie":
                engine_kwargs["theme"] = route.render_theme

            engine = get_render_engine(route.render_engine, **engine_kwargs)
            engine.render(script, audio_output, video_output)
            from mediaforge.generation_log import log_entry

            log_entry(
                stage="render",
                prompt=f"{route.render_engine} engine",
                backend=route.render_engine,
                model=route.render_engine,
                output_path=video_output,
                params={"fps": engine_kwargs.get("fps")},
            )
            result.video_path = video_output
        except Exception as e:
            from mediaforge.generation_log import log_entry

            log_entry(
                stage="render",
                prompt=f"{route.render_engine} engine",
                backend=route.render_engine,
                note=f"failed: {e}",
                verdict="fail",
            )
            result.errors.append(f"Render failed: {e}")
            result.video_path = None

        return result

    @staticmethod
    def _resolve_source(content: str) -> Source:
        """Determine if content is a URL, file path, or raw text."""
        if content.startswith(("http://", "https://")):
            return Source(type=SourceType.URL, content=content)
        path = Path(content)
        if path.exists():
            if path.suffix.lower() == ".pdf":
                return Source(type=SourceType.PDF, content=str(path))
            return Source(type=SourceType.TEXT, content=path.read_text(encoding="utf-8"))
        return Source(type=SourceType.TEXT, content=content)

    def quick_image(self, content: str, output_path: str) -> str:
        """Fast path: text/markdown → PNG image (no audio, no LLM).

        Bypasses Compose+Synthesize stages. Uses markiecli or resvg directly.
        """
        from mediaforge.render import get_render_engine

        profile = analyze_content(content)
        route = Router.route(profile, budget=Budget.DRAFT)
        engine = get_render_engine(route.render_engine)
        return engine.render(content, "", output_path)
