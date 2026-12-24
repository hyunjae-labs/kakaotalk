#!/usr/bin/env python3
"""Draws the pictures in photos/ again (needs Pillow and a Mac's Korean font). The evals only use the finished files."""

import pathlib

from PIL import Image, ImageDraw, ImageFont

HERE = pathlib.Path(__file__).parent / "photos"
FONT = "/System/Library/Fonts/AppleSDGothicNeo.ttc"


def text(draw, at, words, size, color, bold=6):
    draw.text(at, words, font=ImageFont.truetype(FONT, size, index=bold), fill=color)


def parking():
    image = Image.new("RGB", (960, 1280), (150, 152, 150))
    draw = ImageDraw.Draw(image)
    draw.polygon([(0, 1010), (960, 930), (960, 1280), (0, 1280)], fill=(96, 98, 100))
    draw.line([(0, 1130), (960, 1060)], fill=(225, 225, 215), width=14)
    draw.rectangle((270, 0, 690, 1040), fill=(206, 208, 204))
    draw.rectangle((270, 250, 690, 720), fill=(24, 120, 84))
    text(draw, (350, 270), "B3", 210, "white")
    text(draw, (330, 510), "라-52", 130, "white")
    draw.rectangle((270, 960, 690, 1040), fill=(236, 190, 40))
    return image


def receipt():
    image = Image.new("RGB", (900, 1200), (92, 70, 52))
    draw = ImageDraw.Draw(image)
    draw.rectangle((150, 60, 750, 1140), fill=(248, 247, 242))
    text(draw, (300, 110), "달빛 숯불구이", 48, (40, 40, 40))
    rows = [("모둠구이 3인", "57,000"), ("된장찌개", "8,000"), ("공기밥 4", "4,000"), ("음료 3", "9,000")]
    for i, (what, price) in enumerate(rows):
        text(draw, (200, 280 + i * 90), what, 38, (50, 50, 50), 2)
        text(draw, (560, 280 + i * 90), price, 38, (50, 50, 50), 2)
    draw.line((200, 680, 700, 680), fill=(120, 120, 120), width=3)
    text(draw, (200, 720), "합계", 56, (30, 30, 30))
    text(draw, (490, 720), "78,000", 56, (30, 30, 30))
    return image


def menu():
    image = Image.new("RGB", (1200, 900), (38, 44, 40))
    draw = ImageDraw.Draw(image)
    draw.rectangle((60, 60, 1140, 840), outline=(214, 190, 140), width=8)
    text(draw, (420, 110), "오늘의 국수", 72, (240, 226, 190))
    rows = [("비빔국수", "9,000"), ("잔치국수", "8,000"), ("들깨칼국수", "10,000"), ("만두 6개", "6,000")]
    for i, (what, price) in enumerate(rows):
        text(draw, (180, 280 + i * 120), what, 56, "white", 2)
        text(draw, (820, 280 + i * 120), price, 56, "white", 2)
    return image


for draw_one in (parking, receipt, menu):
    draw_one().save(HERE / f"{draw_one.__name__}.jpg", quality=72)
