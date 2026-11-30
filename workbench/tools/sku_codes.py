"""SKU 编码校验/补码工具（9.6.41）。

背景：客户在 ERP 的「SKU 定制」页面看到 3571648227 这个商品的完整编码还是模板，
带 `[部位] [尺码] [色码] [图案码]` 占位符 —— 说明色码/尺码/图案码没填全，编码没真正生成。

这个工具做两件事：
1. **校验**：扫一份 ERP 导出（CSV，或从页面复制的 TSV），逐行报告
   - 完整编码里还留着 `[...]` 占位
   - 色码为空 / 色码与颜色对不上（例如 green 写成 APR）
   - 尺码为空或乱码（`?` / 全角问号）
   - 图案码为空
2. **补码**（`--fix`）：按款式库 `library/styles.json` 的颜色对照表补上色码，
   再按 `<前缀> <部位>-<尺码>-<色码>[0]-<图案码>` 重新拼完整编码，输出一份可导回的 CSV。
   尺码/图案码这类「业务数据」不猜，只报告，不替客户编。

用法：
    python tools/sku_codes.py --csv 导出.csv                  # 只检查
    python tools/sku_codes.py --csv 导出.csv --fix --out 修好.csv
    python tools/sku_codes.py --selftest                     # 用截图里那几行自检
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

LIBRARY = ROOT / "library" / "styles.json"

#: 颜色英文名 / 中文名 → 色码（不含 [0]）。表来自款式库，另外补几个 ERP 里常见的写法。
ALIASES = {
    "green": "GN",
    "墨绿色": "GN",
    "深蓝": "DBU",
    "宝蓝": "BU",
    "酒红": "DRD",
    "花灰": "FGY",
    "杏": "APR",
    "奶茶": "MTC",
    "藕粉": "LPK",
}

PLACEHOLDERS = ("[部位]", "[尺码]", "[色码]", "[图案码]", "[颜色]", "[商品编码]")
BAD_SIZE = {"", "?", "??", "???", "??????????", "？？", "无"}


def load_color_codes() -> dict[str, str]:
    """label / 中文名 → 色码（去掉 [0] 后缀）。"""
    table: dict[str, str] = {}
    if LIBRARY.is_file():
        data = json.loads(LIBRARY.read_text(encoding="utf-8"))
        rows = data if isinstance(data, list) else data.get("styles") or []
        for style in rows:
            for color in style.get("colors") or []:
                code = str(color.get("color_code") or "").strip()
                if not code:
                    continue
                base = code.split("[")[0].strip()
                for key in (color.get("label"), color.get("name_zh")):
                    key = str(key or "").strip()
                    if key:
                        table.setdefault(key.lower(), base)
                        table.setdefault(key, base)
    for key, value in ALIASES.items():
        table.setdefault(key.lower(), value)
        table.setdefault(key, value)
    return table


def strip_variant(text: str) -> str:
    """`white2` / `white-2` / `white(2)` → `white`：同一颜色的第 2 组 SKU 共用同一个色码。"""
    raw = str(text or "").strip()
    trimmed = raw.rstrip("0123456789").rstrip("-_( )）").strip()
    return trimmed or raw


def lookup_code(codes: dict[str, str], color: str) -> str:
    for key in (color, color.lower(), strip_variant(color), strip_variant(color).lower()):
        if key and key in codes:
            return codes[key]
    return ""


def norm_size(text: str) -> bool:
    raw = str(text or "").strip()
    if raw in BAD_SIZE:
        return False
    if raw.count("?") >= 1 and len(raw) <= 4:
        return False
    return True


def read_rows(path: Path) -> tuple[list[dict], list[str]]:
    if path.suffix.lower() == ".xlsx":
        try:
            from openpyxl import load_workbook
        except ImportError:
            raise SystemExit("读 xlsx 需要 openpyxl；或者把表另存成 CSV 再跑")
        sheet = load_workbook(path, read_only=True, data_only=True).worksheets[0]
        raw = [[("" if cell is None else str(cell).strip()) for cell in line] for line in sheet.iter_rows(values_only=True)]
        raw = [line for line in raw if any(line)]
        if not raw:
            return [], []
        headers = [name for name in raw[0] if name]
        rows = [dict(zip(raw[0], line)) for line in raw[1:]]
        return rows, headers
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    lines = [line for line in text.splitlines() if line.strip()]
    delimiter = "\t" if (path.suffix.lower() in {".tsv", ".txt"} or (lines and lines[0].count("\t") > lines[0].count(","))) else ","
    rows = list(csv.DictReader(io.StringIO(text), delimiter=delimiter))
    headers = [key for key in (rows[0].keys() if rows else []) if key is not None]
    # 有的导出末尾会多一个空列（或多打了制表符），DictReader 会塞进 None 键：丢掉，别让它污染输出
    extra = any(None in row for row in rows)
    if extra:
        for row in rows:
            row.pop(None, None)
        print("提示：有几行的字段数比表头多，多出来的内容已忽略（常见于导出时多了制表符）")
    return rows, headers


def duplicates(rows: list[dict], headers: list[str]) -> list[str]:
    """同一颜色建了多组 SKU（ERP 里常见于商品被重复导入）：white / white2 / white3。"""
    col_color = pick(headers, "颜色") or pick(headers, "color")
    if not col_color:
        return []
    groups: dict[str, list[str]] = {}
    for row in rows:
        color = str(row.get(col_color) or "").strip()
        if color:
            groups.setdefault(strip_variant(color).lower(), []).append(color)
    return [f"{'/'.join(names)}（{len(names)} 组）" for names in groups.values() if len(names) > 1]


def pick(headers: list[str], *keywords: str) -> str:
    for header in headers:
        name = str(header or "")
        if all(keyword in name for keyword in keywords):
            return header
    return ""


def audit(rows: list[dict], headers: list[str], codes: dict[str, str],
          force_color: bool = False) -> tuple[list[dict], list[dict]]:
    col_color = pick(headers, "颜色") or pick(headers, "color")
    col_code = pick(headers, "色码")
    col_size = pick(headers, "尺码") or pick(headers, "size")
    col_pattern = pick(headers, "图案码")
    col_part = pick(headers, "部位")
    col_full = pick(headers, "完整编码")
    col_item = pick(headers, "商品编码") or pick(headers, "款号")

    problems: list[dict] = []
    fixed: list[dict] = []
    for index, row in enumerate(rows, start=1):
        color = str(row.get(col_color) or "").strip()
        code = str(row.get(col_code) or "").strip()
        size = str(row.get(col_size) or "").strip()
        pattern = str(row.get(col_pattern) or "").strip()
        full = str(row.get(col_full) or "").strip()
        issues: list[str] = []

        left = [mark for mark in PLACEHOLDERS if mark in full]
        if left:
            issues.append("完整编码还有占位：" + " ".join(left))
        expected = lookup_code(codes, color)
        code_base = code.split("[")[0].strip()
        if not expected:
            issues.append(f"颜色「{color}」不在颜色对照表里，色码要人工确认")
        elif not code:
            issues.append(f"色码为空（应为 {expected}）")
        elif code_base.upper() != expected.upper():
            issues.append(f"色码 {code} 与颜色 {color} 不符（应为 {expected}）")
        if not norm_size(size):
            issues.append(f"尺码异常（值为「{size}」，像是乱码或没填）")
        if not pattern:
            issues.append("图案码为空")

        if issues:
            problems.append({
                "row": index,
                "item": str(row.get(col_item) or ""),
                "color": color,
                "issues": issues,
            })

        # 能补的先补：色码（用对照表），其余字段保留原值
        if not code_base and expected:
            code_base = expected
        elif expected and code_base.upper() == expected.upper():
            code_base = expected  # 统一成表里的大小写（wh → WH）
        elif expected and code_base.upper() != expected.upper() and force_color:
            code_base = expected  # --force-color：连错码一起按对照表纠正
        new_code = (code_base + "[0]") if code_base else ""
        new_row = dict(row)
        if new_code and col_code:
            new_row[col_code] = new_code
        if col_full and col_item:
            prefix = str(row.get(col_item) or "").strip()
            part = str(row.get(col_part) or "").strip()
            if prefix:
                pieces = [prefix + (part if part else "[部位]")]
                pieces.append(size if norm_size(size) else "[尺码]")
                pieces.append(new_code or "[色码]")
                pieces.append(pattern or "[图案码]")
                new_row[col_full] = "-".join(pieces)
        fixed.append(new_row)
    return problems, fixed


def selftest() -> int:
    """用客户截图里那几行做自检（3571648227 / 03#YLWY）。"""
    rows = [
        {"商品编码": "510800-03#YLWY", "颜色": "white", "尺码": "?????????? ???", "部位": "印刷",
         "色码": "wh", "图案码": "", "完整编码": "510800-03#YLWY[部位]-[尺码]-WH[0]-[图案码]"},
        {"商品编码": "510800-03#YLWY", "颜色": "green", "尺码": "?????????? ???", "部位": "印刷",
         "色码": "APR", "图案码": "", "完整编码": "510800-03#YLWY[部位]-[尺码]-APR[0]-[图案码]"},
        {"商品编码": "510800-03#YLWY", "颜色": "white2", "尺码": "?????????? ???", "部位": "印刷",
         "色码": "", "图案码": "", "完整编码": "510800-03#YLWY[部位]-[尺码]-[色码][0]-[图案码]"},
    ]
    headers = list(rows[0].keys())
    codes = load_color_codes()
    problems, fixed = audit(rows, headers, codes)
    print(f"自检：{len(rows)} 行，发现问题 {len(problems)} 行")
    for item in problems:
        print(f"  第 {item['row']} 行 {item['color']}: " + "；".join(item["issues"]))
    print("补码结果：")
    for row in fixed:
        print("  ", row["颜色"], "->", row["色码"] or "(空)", "|", row["完整编码"])

    ok = True
    def want(cond: bool, label: str) -> None:
        nonlocal ok
        print(("  ✓ " if cond else "  ✗ ") + label)
        ok = ok and cond

    print("断言：")
    want(all("占位" in " ".join(p["issues"]) for p in problems), "三行都报到「占位残留」")
    want(any("尺码" in " ".join(p["issues"]) for p in problems), "报到尺码乱码")
    green = next(p for p in problems if p["color"] == "green")
    want(any("不符" in i for i in green["issues"]), "报到 green 的色码写成了 APR")
    want(fixed[2]["色码"].upper().startswith("WH"), "white2 的色码按对照表补成 WH[0]")
    want("[色码]" not in fixed[2]["完整编码"], "补完以后不再有 [色码] 占位")
    _, forced = audit(rows, headers, codes, force_color=True)
    want(forced[1]["色码"].upper().startswith("GN"), "--force-color 把 green 的 APR 纠正成 GN")
    return 0 if ok else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--csv", default="", help="ERP 导出的 CSV/TSV")
    parser.add_argument("--fix", action="store_true", help="按对照表补色码并重拼完整编码")
    parser.add_argument("--force-color", action="store_true",
                        help="补码时把「颜色与色码不符」的行也按对照表改掉（默认只报告不改）")
    parser.add_argument("--out", default="", help="--fix 输出的文件")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()

    if args.selftest or not args.csv:
        return selftest()

    path = Path(args.csv)
    if not path.is_file():
        print("找不到文件：", path)
        return 2
    rows, headers = read_rows(path)
    if not rows:
        print("文件里没有数据行")
        return 2
    codes = load_color_codes()
    problems, fixed = audit(rows, headers, codes, force_color=args.force_color)
    print(f"共 {len(rows)} 行，有问题 {len(problems)} 行")
    for item in problems[:200]:
        print(f"  第 {item['row']} 行 {item['item']} / {item['color']}: " + "；".join(item["issues"]))
    if len(problems) > 200:
        print(f"  …（还有 {len(problems) - 200} 行）")
    dup = duplicates(rows, headers)
    if dup:
        print("重复颜色组（同一颜色建了多组 SKU，通常要删掉多的）：" + "；".join(dup))
    if args.fix:
        out = Path(args.out or (path.with_name(path.stem + "-修好.csv")))
        if out.suffix.lower() == ".xlsx":
            from openpyxl import Workbook
            book = Workbook()
            sheet = book.active
            sheet.title = "SKU"
            sheet.append(headers)
            for row in fixed:
                sheet.append([row.get(name, "") for name in headers])
            for column, name in enumerate(headers, start=1):
                sheet.column_dimensions[sheet.cell(row=1, column=column).column_letter].width = max(12, min(40, len(str(name)) * 2 + 6))
            book.save(out)
        else:
            with out.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=headers, extrasaction="ignore")
                writer.writeheader()
                writer.writerows(fixed)
        left = sum(
            1 for row in fixed
            if any(mark in str(row.get(pick(headers, "完整编码"), "") or "") for mark in PLACEHOLDERS)
        )
        print(f"已写出：{out}")
        print(f"补完后仍有占位的行：{left}（这些是尺码/图案码本身没填，需要业务补）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
