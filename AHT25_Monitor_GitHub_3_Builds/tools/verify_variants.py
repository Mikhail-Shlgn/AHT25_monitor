from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
VARIANTS = ["AHT25_Windows7_x86", "AHT25_Windows7_x64", "AHT25_Windows10_plus"]


def normalize(text: str) -> str:
    for binding in ("PyQt5", "PySide2", "PySide6"):
        text = text.replace(binding, "QT_BINDING")
    text = text.replace("app.exec_()", "app.exec()")
    text = text.replace("dialog.exec_()", "dialog.exec()")
    text = text.replace("from QT_BINDING.QtGui import QAction, QKeySequence",
                        "from QT_BINDING.QtGui import QKeySequence\nfrom QT_BINDING.QtWidgets import QAction")
    return text


def main() -> int:
    base = ROOT / VARIANTS[0]
    base_files = {p.relative_to(base).as_posix() for p in base.rglob("*.py")}
    errors = []
    for variant in VARIANTS[1:]:
        folder = ROOT / variant
        files = {p.relative_to(folder).as_posix() for p in folder.rglob("*.py")}
        if files != base_files:
            errors.append(f"{variant}: different Python file set; missing={sorted(base_files-files)}, extra={sorted(files-base_files)}")
            continue
        for rel in sorted(base_files):
            a = normalize((base / rel).read_text(encoding="utf-8"))
            b = normalize((folder / rel).read_text(encoding="utf-8"))
            if a != b:
                errors.append(f"{variant}: logic differs in {rel}")
    if errors:
        print("Variant parity check FAILED:")
        print("\\n".join(errors))
        return 1
    print("Variant parity check passed: application logic matches; only Qt binding/API adaptations differ.")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
