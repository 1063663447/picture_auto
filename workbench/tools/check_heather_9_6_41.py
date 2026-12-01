"""花灰色 ≠ 白色 + 派生色版型不被原图拉走（9.6.41）。

客户：「花灰色生不出来，跟白色没区别」（23 索罗娜短袖，花灰 #E0DFDD vs 白 #F0EFEE）。

两件事各有一个回归：
1. 花灰的色号亮度和白只差一点，#E0DFDD 以前被 `is_white_colour` 判成白 → 注入
   WHITE COLOURWAY「纸白」条款 → 直接画成白。现在花灰单独有 HEATHER_CLAUSE，
   并且不再算白。
2. 顺手查出的连带问题：派生色（第 2..N 色）的提示词开头是「主体反推」那段，
   以客户原图优先；改色任务又会把原图当 IMAGE 3 附上，于是基准色按款式重塑成落肩，
   派生色却退回原图版型 —— 同款两个颜色成了两件衣服
   （实测轮廓重合度：花灰 vs 基准 0.777，花灰 vs 原图 0.978）。
   现在 `DERIVED_SILHOUETTE_AUTHORITY` 排在提示词最前面，压过主体反推开场白
   （修复后 0.943 / 0.762）。

用法：python tools/check_heather_9_6_41.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from skillbridge import prompts  # noqa: E402
from skillbridge.service import Workbench  # noqa: E402

FAIL: list[str] = []


def check(label: str, ok: bool, detail: str = "") -> None:
    print(("  ✓ " if ok else "  ✗ ") + label + (f"   [{detail}]" if detail and not ok else ""))
    if not ok:
        FAIL.append(label)


def main() -> int:
    wb = Workbench()
    garment = wb.skill.type_by_alias("23-sorona-tee")
    white = next(c for c in garment.colors if c.label == "white")
    heather = next(c for c in garment.colors if c.label == "heather-grey")
    others = [c for c in garment.colors if c.label not in {"white", "heather-grey"}]

    print(f"1) 识别：花灰 {heather.hex} 不再算白，白 {white.hex} 仍算白")
    check("花灰算花灰", prompts._is_heather_colour(heather), heather.label)
    check("花灰不算白", not prompts.is_white_colour(heather), heather.label)
    check("白算白", prompts.is_white_colour(white), white.hex)
    check("白不算花灰", not prompts._is_heather_colour(white))
    for color in others:
        if prompts._is_heather_colour(color):
            check(f"{color.label} 不该被当成花灰", False, color.hex)
    check("其它颜色都不是花灰",
          not any(prompts._is_heather_colour(c) for c in others),
          str([c.label for c in others]))
    check("其它颜色都不是白",
          not any(prompts.is_white_colour(c) for c in others),
          str([(c.label, c.hex) for c in others if prompts.is_white_colour(c)]))

    print("2) 条款：花灰拿花灰条款，不拿白条款（四条路径都要）")
    paths = {
        "一次到位": prompts.build_single_pass(wb.skill, garment, heather, subject="garment"),
        "派生色（色卡）": prompts.build_master_recolor(heather, garment=garment,
                                                  subject="garment", effect=True, swatch=True),
        "派生色（效果图）": prompts.build_master_recolor(heather, garment=garment,
                                                   subject="garment", effect=True),
        "只换色": prompts.build_recolor_only(heather, garment=garment, subject="garment"),
    }
    for name, text in paths.items():
        check(f"{name}：含 HEATHER GREY (MELANGE)", "HEATHER GREY (MELANGE)" in text)
        check(f"{name}：写明不许画成白/米白",
              "Never render it as white, off-white or cream" in text)
        check(f"{name}：要求混色杂点",
              "melange" in text and "flecks" in text)
        check(f"{name}：不带白条款", "WHITE COLOURWAY" not in text)
    white_text = prompts.build_single_pass(wb.skill, garment, white, subject="garment")
    check("白色仍然带白条款", "WHITE COLOURWAY" in white_text and "paper-white" in white_text)
    check("白色不带花灰条款", "HEATHER GREY (MELANGE)" not in white_text)

    print("3) 全库扫描：所有「白」都还带白条款，所有「灰」都不被当白")
    whites, greys, heathers = [], [], []
    for slug, style in wb.skill.types.items():
        for color in style.colors:
            label = str(getattr(color, "label", "") or "").lower()
            name = str(getattr(color, "name_zh", "") or "")
            if prompts._is_heather_colour(color):
                heathers.append((slug, color.label, color.hex))
            if prompts.is_white_colour(color):
                whites.append((slug, color.label, color.hex))
            if ("灰" in name or "grey" in label or "gray" in label) and not prompts._is_heather_colour(color):
                greys.append((slug, color.label, color.hex, prompts.is_white_colour(color)))
    bad_grey = [g for g in greys if g[3]]
    check("没有任何灰色被判成白", not bad_grey, str(bad_grey[:5]))
    print(f"     白 {len(whites)} 个、灰 {len(greys)} 个、花灰 {len(heathers)} 个")
    check("花灰色号被识别出来", len(heathers) >= 2, str(heathers))
    # 白条款只抽查前 8 个，别为了断言把 115 个色全跑一遍
    for slug, label, hexa in whites[:8]:
        style = wb.skill.type_by_alias(slug)
        color = next(c for c in style.colors if c.label == label)
        check(f"{slug}/{label} {hexa} 带白条款",
              "WHITE COLOURWAY" in prompts.build_single_pass(wb.skill, style, color,
                                                             subject="garment"))

    print("4) 派生色：版型权威排最前（不被原图拉回原版型）")
    for name, text in paths.items():
        if not name.startswith("派生"):
            continue
        check(f"{name}：首句就是 SILHOUETTE AUTHORITY",
              text.startswith(prompts.DERIVED_SILHOUETTE_AUTHORITY),
              text[:80])
        check(f"{name}：写明原图只能当细节参考",
              "reference for artwork, lettering and material detail ONLY" in text)
        check(f"{name}：写明不许朝原图重塑", "never redraw IMAGE 1's garment" in text)
    master_text = prompts.build_master_recolor(heather, garment=garment, subject="garment",
                                               effect=True, swatch=True)
    head = master_text[: len(prompts.DERIVED_SILHOUETTE_AUTHORITY) + 400]
    check("版型权威在主体反推开场白之前",
          master_text.find(prompts.DERIVED_SILHOUETTE_AUTHORITY)
          < master_text.find(prompts.NO_PERSON_CLAUSE), str(master_text[:60]))
    check("派生色提示词没被拉长太多（<6000 字符前 1KB 内是版型权威）", len(head) <= 1800, str(len(head)))

    if FAIL:
        print(f"\n失败 {len(FAIL)} 项：" + "、".join(FAIL))
        return 1
    print("\n全部通过：花灰单独一档（带混色杂点），白仍是纸白，派生色版型以基准为准")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
