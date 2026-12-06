"""Build docs/social-preview.png, the 1280x640 picture GitHub shows when the
repository link is shared (Settings > General > Social preview).

It puts the name, a one-line description and docs/strikelines.png on one card.
Run: python tools/make_social_preview.py
"""
import os

from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHOT = os.path.join(ROOT, 'docs', 'strikelines.png')
OUT = os.path.join(ROOT, 'docs', 'social-preview.png')

W, H = 1280, 640
BG = (246, 247, 249)
INK = (30, 32, 36)
SOFT = (96, 100, 108)
RED = (200, 40, 40)
FONTS = os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts')


def font(name, size):
    try:
        return ImageFont.truetype(os.path.join(FONTS, name), size)
    except OSError:
        return ImageFont.load_default()


def main():
    card = Image.new('RGB', (W, H), BG)
    draw = ImageDraw.Draw(card)

    title = 'StrikeLines'
    tfont = font('segoeuib.ttf', 92)
    tw = draw.textlength(title, font=tfont)
    tx, ty = (W - tw) / 2, 48
    draw.text((tx, ty), title, font=tfont, fill=INK)
    # a red strike through the second half of the name, like a struck line
    left, top, right, bottom = draw.textbbox((tx, ty), title, font=tfont)
    mid = (top + bottom) // 2 + 4
    half = tx + draw.textlength('Strike', font=tfont)
    draw.rectangle([half, mid - 3, right, mid + 3], fill=RED)

    sub = 'A strike-through column for Notepad++. Click a line to strike it.'
    sfont = font('segoeui.ttf', 34)
    sw = draw.textlength(sub, font=sfont)
    draw.text(((W - sw) / 2, 176), sub, font=sfont, fill=SOFT)

    shot = Image.open(SHOT).convert('RGB')
    scale = min((W - 120) / shot.width, (H - 300) / shot.height)
    shot = shot.resize((round(shot.width * scale), round(shot.height * scale)), Image.LANCZOS)
    sx, sy = (W - shot.width) // 2, 262 + (H - 262 - 40 - shot.height) // 2
    draw.rectangle([sx - 2, sy - 2, sx + shot.width + 1, sy + shot.height + 1], fill=(200, 203, 209))
    card.paste(shot, (sx, sy))

    card.save(OUT, optimize=True)
    print('wrote', OUT, os.path.getsize(OUT), 'bytes', card.size)


if __name__ == '__main__':
    main()
