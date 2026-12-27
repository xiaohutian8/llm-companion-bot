"""Build one AstrBot upload per plugin, with no external packages or network calls."""

import io
import os
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parent
COMMON = ("main.py", "metadata.yaml", "_conf_schema.json", "requirements.txt")
FILES = {
    "companion_core": (*COMMON, "common.py"),
    "file_reader": (*COMMON, "extract.py"),
    "video_digest": COMMON,
}


def archive(name: str) -> bytes:
    """Package only the reviewed source files, never a live plugin directory."""
    files = FILES[name]
    folder = ROOT.resolve() / "plugins" / name
    if folder.resolve() != folder or not folder.is_dir():
        raise ValueError(f"插件目录缺失或是链接：{name}")
    contents = {}
    for filename in files:
        source = folder / filename
        if source.is_symlink() or not source.is_file():
            raise ValueError(f"缺少源文件或源文件是链接：{name}/{filename}")
        contents[filename] = source.read_text(encoding="utf-8")
    if f"name: {name}" not in contents["metadata.yaml"].splitlines():
        raise ValueError(f"插件名称与目录不一致：{name}")
    license_file = ROOT / "LICENSE"
    if license_file.is_symlink():
        raise ValueError("请使用仓库原有的 LICENSE 文件。")
    contents["LICENSE"] = license_file.read_text(encoding="utf-8")
    contents["README.md"] = (
        f"# {name}\n\n"
        "先安装 companion_core，再按需安装 file_reader 和 video_digest。"
        "三个插件需要相同的 owner_id 和 owner_platform_id。\n\n"
        "Install companion_core first. Keep the owner and platform IDs identical across plugins.\n\n"
        "[配置、升级说明与源码 · Setup and source](https://github.com/xiaohutian8/llm-companion-bot)\n"
    )
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as bundle:
        for filename, text in contents.items():
            entry = ZipInfo(f"{name}/{filename}")
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            bundle.writestr(entry, text.encode("utf-8"), compress_type=ZIP_DEFLATED)
    return buffer.getvalue()


def build(output: Path) -> list[Path]:
    packages = {name: archive(name) for name in FILES}
    output.mkdir(parents=True, exist_ok=True)
    if output.is_symlink() or output.is_junction():
        raise ValueError("请使用独立的输出目录。")
    paths = []
    with tempfile.TemporaryDirectory(dir=output) as temp:
        for name, data in packages.items():
            staged = Path(temp) / f"{name}.zip"
            staged.write_bytes(data)
            target = output / staged.name
            os.replace(staged, target)
            paths.append(target)
    return paths


if __name__ == "__main__":
    for path in build(ROOT / "dist"):
        print(f"dist/{path.name}  ({path.stat().st_size} bytes)")
    print("请先导入 companion_core.zip，再按需导入另外两个 ZIP。")
