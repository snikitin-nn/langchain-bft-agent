"""Карточка-превью для проекта качества данных.

Одна картинка с ключевыми находками: её можно вставить в README и поставить
social preview репозитория, чтобы цифры были видны до открытия файлов.
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
WIDTH, HEIGHT = 1200, 630
BG = "#ffffff"
INK = "#111827"
MUTED = "#6b7280"
ACCENT = "#b3541e"
RULE = "#e5e7eb"

FINDINGS = [
    ("299", "нарушений в 20 проверках"),
    ("6,7%", "участников без телефона"),
    ("16,7%", "служений без ответственного"),
    ("20", "вакантных смен с исполнителем"),
    ("40", "запланированных смен в прошлом"),
]


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = [r"C:\Windows\Fonts\segoeuib.ttf" if bold else r"C:\Windows\Fonts\segoeui.ttf",
                  r"C:\Windows\Fonts\arialbd.ttf" if bold else r"C:\Windows\Fonts\arial.ttf"]
    for path in candidates:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def main() -> int:
    image = Image.new("RGB", (WIDTH, HEIGHT), BG)
    draw = ImageDraw.Draw(image)

    draw.text((64, 56), "Качество данных: раздел «График»", fill=INK, font=font(40, bold=True))
    draw.text((64, 112), "PostgreSQL, 20 проверок, две реализации: SQL и pandas",
              fill=MUTED, font=font(22))

    draw.line([(64, 168), (WIDTH - 64, 168)], fill=RULE, width=2)

    top = 188
    row_height = 66
    for index, (value, label) in enumerate(FINDINGS):
        y = top + index * row_height
        draw.text((64, y), value, fill=ACCENT, font=font(38, bold=True))
        draw.text((260, y + 12), label, fill=INK, font=font(24))

    draw.line([(64, HEIGHT - 104), (WIDTH - 64, HEIGHT - 104)], fill=RULE, width=2)
    draw.text((64, HEIGHT - 84),
              "Набор синтетический: 258 дефектов внедрено намеренно, проверки нашли 299.",
              fill=MUTED, font=font(19))
    draw.text((64, HEIGHT - 52),
              "Два класса дефектов не пропускает сама схема - это отдельный вывод отчёта.",
              fill=MUTED, font=font(19))

    out = HERE / "portfolio_card.png"
    image.save(out)
    print("карточка:", out, image.size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
