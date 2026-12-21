"""Generate crisp multi-resolution ClearBudget Windows icon.ico."""

from pathlib import Path
from PIL import Image, ImageDraw

def make_icon(out_path: Path) -> None:
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Dark slate rounded background
    draw.rounded_rectangle((8, 8, 248, 248), radius=52, fill="#0f172a", outline="#10b981", width=6)

    # Shield / house silhouette
    shield = [(128, 42), (200, 88), (200, 166), (128, 214), (56, 166), (56, 88)]
    draw.polygon(shield, fill="#112a2e", outline="#10b981", width=6)

    # Clean ledger bars inside
    draw.rounded_rectangle((84, 138, 106, 182), radius=6, fill="#34d399")
    draw.rounded_rectangle((117, 114, 139, 182), radius=6, fill="#22d3ee")
    draw.rounded_rectangle((150, 92, 172, 182), radius=6, fill="#10b981")

    # Roof accent
    draw.line([(78, 102), (128, 68), (178, 102)], fill="#f8fafc", width=8, joint="curve")

    img.save(out_path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])

if __name__ == "__main__":
    make_icon(Path(__file__).resolve().parent / "icon.ico")
