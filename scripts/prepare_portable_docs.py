"""Publish source and historical references for readers of a movable Windows ZIP."""
import argparse
import os
import re
import sys
from pathlib import Path
from urllib.parse import quote

SOURCE = Path(__file__).resolve().parents[1]
if __package__ in {None, ""}:
    # The embedded interpreter's ._pth does not add the invoked script's folder.
    sys.path.insert(0, str(SOURCE))
from scripts.export_rebuild_source import included


# The authored guides preserve the locations used during the original runs.
# Only the release copies are transformed. These patterns never parse user input.
SOURCE_ROOT = re.compile(r"[a-z]:[\\/]+global_static_concurrency_design(?![a-z0-9_-])", re.I)
SOURCE_LINK = re.compile(
    r"\[([^\]\n]+)\]\(<?(?:file:///)?[a-z]:[\\/]+global_static_concurrency_design"
    r"[\\/]+([^)>\n]+)>?\)", re.I
)
PROFILE = re.compile(r"[a-z]:[\\/]+Users[\\/]+(?!Public[\\/]|Default[\\/])"
                     r"[^\\/\s`<>\"|]+(?=[\\/])", re.I)
HISTORICAL_VOLUME = re.compile(
    r"[a-z]:[\\/]+(?=ECRAStudio-(?:build|data)|ECRA-(?:NATIVE|INAV|U16|UI84|WHOLE|GOLDEN|[BNO][0-9])"
    r"|ecra_stm32_validation|stm32_RAG|stm32[\\/]_RAG|ecra-(?:bench|check-new)|CLion[\\/])", re.I
)


def prepare_guide(text, guide, bundle, source=SOURCE):
    def source_link(match):
        label, reference = match.groups()
        reference = reference.replace("\\", "/")
        name, _, lineno = reference.rpartition(":")
        if not lineno.isdecimal():
            name, lineno = reference, ""
        target = (bundle / name).resolve()
        if target.is_relative_to(bundle) and target.is_file():
            url = quote(Path(os.path.relpath(target, guide.parent)).as_posix(), safe="/.")
            if lineno:
                label += f"（第 {lineno} 行）"
            return f"[{label}]({url})"
        original = (source / name).resolve()
        kind = "配套源码" if original.is_relative_to(source) and original.is_file() and included(name) else "历史验收路径"
        return f"{label}（{kind} `{reference}`）"

    result = SOURCE_LINK.sub(source_link, text)
    result = SOURCE_ROOT.sub("D:/ECRA/source", result)
    result = PROFILE.sub("%USERPROFILE%", result)
    result = HISTORICAL_VOLUME.sub("〈历史验收盘〉/", result)
    if result == text:
        return text
    note = ("本手册中的 D:/ECRA/source 是可替换的源码路径示例。"
            "配套源码引用保留文件和行号。〈历史验收盘〉和历史验收路径标明旧批次记录的原始位置。")
    lines = result.splitlines(keepends=True)
    at = 1 if lines and lines[0].startswith("# ") else 0
    lines.insert(at, "\n" + ("> " if guide.suffix.lower() == ".md" else "") + note + "\n\n")
    return "".join(lines)


def prepare(bundle):
    bundle = bundle.resolve()
    directories = (bundle, bundle / "docs", bundle / "docs/fixes",
                   bundle / "docs/rearchitecture", bundle / "docs/rearchitecture/ui")
    changed = 0
    for directory in directories:
        for guide in directory.iterdir():
            if not guide.is_file() or guide.suffix.lower() not in {".md", ".txt"}:
                continue
            raw = guide.read_bytes()
            encoding = "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
            original = raw.decode(encoding)
            published = prepare_guide(original, guide, bundle)
            if published != original:
                guide.write_bytes(published.encode(encoding))
                changed += 1
    return changed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    args = parser.parse_args()
    print(f"Localized {prepare(args.bundle)} release guides")
