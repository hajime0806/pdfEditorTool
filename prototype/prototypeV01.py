"""試作 V0.1: PyMuPDF で「隠す＋書く」「順番」「完全に消す」を確認する。

実行: ./venv/bin/python prototypeV01.py
出力: このファイルと同じフォルダの out/
終了コード: 全項目 OK なら 0、NG があれば 1
"""

import re
import sys
import unicodedata
from pathlib import Path

import pymupdf

OUT_DIR = Path(__file__).resolve().parent / "out"
FONT_PATH = Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")

TITLE = "工事日報（試作用サンプル）"
NORMAL_LINE = "本日の作業：1階スラブ配筋検査を実施した。"
TARGET_LINE = "機密番号：1234-5678（担当：髙橋﨑）"
SECRET = "1234-5678"

NEW_SHORT = "差替後の番号：9876-5432"
NEW_LONG = (
    "髙橋﨑の邸宅は延べ面積128.5㎡で、①の区画にあります。"
    "これはフォントの欠けを確認するための長い文章です。"
    "環境依存文字と単位記号が正しく描けるかを確かめます。"
)

PAGE_WIDTH, PAGE_HEIGHT = 595, 842  # A4 (pt)
MARGIN = 56
PADDING = 4
SHORT_SIZE = 12
LONG_SIZE = 11
LINE_HEIGHT = 1.5
NO_LINE_START = "、。）」』】"
DPI = 150


def write_lines(page, font, items):
    """items = [(x, baseline_y, size, text), ...] をページの最前面に書く。"""
    writer = pymupdf.TextWriter(page.rect)
    for x, y, size, text in items:
        writer.append((x, y), text, font=font, fontsize=size)
    writer.write_text(page, color=(0, 0, 0), overlay=True)


def draw_white(page, rect):
    page.draw_rect(rect, color=None, fill=(1, 1, 1), overlay=True)


def wrap(text, font, size, width):
    """幅に収まるよう1文字ずつ折り返す。行頭に来てはいけない記号は前の行に残す。"""
    lines, current = [], ""
    limit = width - size  # 行末にぶら下げる記号1文字分を空けておく
    for char in text:
        too_wide = font.text_length(current + char, fontsize=size) > limit
        if current and too_wide and char not in NO_LINE_START:
            lines.append(current)
            current = char
        else:
            current += char
    if current:
        lines.append(current)
    return lines


def loose(text):
    """照合用の正規化。

    同じ字形を共有する別の文字（ソフトハイフン等）で取り出される場合があり、
    厳密一致だけだと「消えた」と誤判定しうるため、ハイフン類と空白の差をならす。
    """
    text = re.sub(r"[\u00ad\u2010-\u2015\u2212]", "-", text)
    return re.sub(r"\s", "", unicodedata.normalize("NFKC", text))


def find_target_rect(page):
    """対象の行の範囲を、PDF から取り出した文字の位置で求める。"""
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            text = "".join(span["text"] for span in line["spans"])
            if loose(SECRET) in loose(text):
                return pymupdf.Rect(line["bbox"])
    raise RuntimeError("元 PDF から対象の行が見つかりません")


def replacement_layout(target, font):
    """差し替え文字の配置と、それを覆う白い四角の範囲を返す。

    差し替え文は対象の行より長いため、四角は対象の行を含んで右と下に広げる。
    """
    cover = pymupdf.Rect(
        target.x0 - PADDING, target.y0, PAGE_WIDTH - MARGIN + PADDING, target.y1
    )
    y = cover.y0 + PADDING + SHORT_SIZE
    items = [(target.x0, y, SHORT_SIZE, NEW_SHORT)]
    width = PAGE_WIDTH - MARGIN - target.x0
    for line in wrap(NEW_LONG, font, LONG_SIZE, width):
        y += LONG_SIZE * LINE_HEIGHT
        items.append((target.x0, y, LONG_SIZE, line))
    cover.y1 = max(cover.y1, y + LONG_SIZE * 0.5 + PADDING)
    return cover, items


def save(doc, path):
    # 追記保存ではなく、常に全体を書き直す
    doc.save(path, garbage=4, deflate=True)


def make_base(path, font):
    with pymupdf.open() as doc:
        page = doc.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
        write_lines(
            page,
            font,
            [
                (MARGIN, 80, 20, TITLE),
                (MARGIN, 130, 14, NORMAL_LINE),
                (MARGIN, 170, 14, TARGET_LINE),
            ],
        )
        save(doc, path)


def make_overlay(base, path, font, cover, items, rect_first):
    with pymupdf.open(base) as doc:
        page = doc[0]
        if rect_first:
            draw_white(page, cover)
            write_lines(page, font, items)
        else:
            write_lines(page, font, items)
            draw_white(page, cover)
        save(doc, path)


def make_redacted(base, path, target):
    with pymupdf.open(base) as doc:
        page = doc[0]
        page.add_redact_annot(target, fill=(1, 1, 1))
        page.apply_redactions()
        save(doc, path)


def render(pdf_path):
    with pymupdf.open(pdf_path) as doc:
        doc[0].get_pixmap(dpi=DPI).save(pdf_path.with_suffix(".png"))


def extract(pdf_path):
    with pymupdf.open(pdf_path) as doc:
        return doc[0].get_text()


def dark_pixels(pdf_path, rect):
    """範囲内の暗い画素数。文字が見えているかどうかの判定に使う。"""
    with pymupdf.open(pdf_path) as doc:
        pix = doc[0].get_pixmap(dpi=DPI, clip=rect, colorspace=pymupdf.csGRAY)
        return sum(1 for value in pix.samples if value < 128)


def contains_reason(needle, text):
    if needle in text:
        return f"「{needle}」が抽出文字にある"
    if loose(needle) in loose(text):
        return f"「{needle}」は厳密一致せず、似た別の文字コードで抽出された"
    return f"「{needle}」が抽出文字にない"


def run_checks(paths, font, cover):
    base_text = extract(paths["base"])
    a_text = extract(paths["outA"])
    b_text = extract(paths["outB"])
    results = []

    def check(name, ok, reason):
        results.append(ok)
        print(f"{name}: {'OK' if ok else 'NG'}（{reason}）")

    check(
        "A 差し替え文字の抽出", NEW_SHORT in a_text, contains_reason(NEW_SHORT, a_text)
    )

    special = ["髙橋﨑", "㎡", "①"]
    # 元の行にも「髙橋﨑」があるため、件数が元 PDF より増えたことを見る
    counts = {s: (base_text.count(s), a_text.count(s)) for s in special}
    check(
        "A 異体字・単位記号・環境依存文字の抽出",
        all(after > before for before, after in counts.values()),
        "、".join(f"{s} 元{b}件→A{a}件" for s, (b, a) in counts.items()),
    )

    check(
        "A 隠した元の文字がデータに残る",
        SECRET in a_text,
        contains_reason(SECRET, a_text),
    )

    # 元 PDF で取り出せていなければ「消えた」とは言えないので、それも条件に含める
    in_base = loose(SECRET) in loose(base_text)
    remains = [s for s in (SECRET, *SECRET.split("-")) if loose(s) in loose(b_text)]
    check(
        "B 消した文字が抽出されない",
        in_base and not remains,
        f"元 PDF では抽出{'できる' if in_base else 'できない'}、"
        f"B に残る文字: {'、'.join(remains) or 'なし'}",
    )

    kept = {"タイトル": TITLE in b_text, "通常の行": NORMAL_LINE in b_text}
    check(
        "B 対象行以外の文字が残る",
        all(kept.values()),
        "、".join(f"{k}{'あり' if v else 'なし'}" for k, v in kept.items()),
    )

    # 以下はブリーフの合格基準 1・3 を機械的に見るための追加項目
    dark_a = dark_pixels(paths["outA"], cover)
    dark_a2 = dark_pixels(paths["outA2"], cover)
    check(
        "追加 描いた順に重なる",
        dark_a > 0 and dark_a2 == 0,
        f"四角の範囲の暗い画素 A={dark_a}、A2={dark_a2}",
    )

    missing = sorted({c for c in NEW_SHORT + NEW_LONG if not font.has_glyph(ord(c))})
    long_ok = NEW_LONG in re.sub(r"\s", "", a_text)
    check(
        "追加 文字の欠けがない",
        not missing and long_ok,
        f"フォントにない文字: {''.join(missing) or 'なし'}、"
        f"長文の全文一致: {'あり' if long_ok else 'なし'}",
    )
    return all(results)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if not FONT_PATH.is_file():
        sys.exit(f"フォントが見つかりません: {FONT_PATH}")
    OUT_DIR.mkdir(exist_ok=True)

    font = pymupdf.Font(fontfile=str(FONT_PATH))
    paths = {
        name: OUT_DIR / f"{name}.pdf" for name in ("base", "outA", "outA2", "outB")
    }

    make_base(paths["base"], font)
    with pymupdf.open(paths["base"]) as doc:
        target = find_target_rect(doc[0])
    cover, items = replacement_layout(target, font)

    make_overlay(paths["base"], paths["outA"], font, cover, items, rect_first=True)
    make_overlay(paths["base"], paths["outA2"], font, cover, items, rect_first=False)
    make_redacted(paths["base"], paths["outB"], target)

    for path in paths.values():
        render(path)

    return 0 if run_checks(paths, font, cover) else 1


if __name__ == "__main__":
    sys.exit(main())
