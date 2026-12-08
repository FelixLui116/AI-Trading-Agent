"""Create empty runtime placeholders without overwriting captured research."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for site in ("pixel-ai-office", "pixel-ai-office-site"):
    folder = ROOT / "sites" / site / "dist"
    for name, variable in (("office-pipeline-data.js", "OFFICE_PIPELINE"), ("news-handoff-data.js", "NEWS_HANDOFF")):
        target = folder / name
        if not target.exists():
            target.write_text(f"// No live research included in the source backup.\nwindow.{variable} = null;\n", encoding="utf-8")
(ROOT / "reports" / "qa").mkdir(parents=True, exist_ok=True)
print("Local placeholders ready. Bundled sample data is historical, not live.")
