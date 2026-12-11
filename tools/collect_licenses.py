"""Copy the licence texts of everything bundled in the EXE next to it.

    python tools/collect_licenses.py dist/AfetRota
"""
import re
import shutil
import sys
from importlib import metadata
from pathlib import Path

ROOTS = ["pywebview", "pyinstaller"]        # pyinstaller: its bootloader is in the EXE
BUILD_ONLY = {"altgraph", "packaging", "pefile", "pywin32-ctypes", "setuptools",
              "pyinstaller-hooks-contrib", "macholib"}
WANTED = re.compile(r"(licen[cs]e|copying|notice|authors)", re.IGNORECASE)


def installed_tree(names):
    """The distributions and their installed requirements (optional extras skipped)."""
    found, queue = {}, list(names)
    while queue:
        name = queue.pop()
        key = re.sub(r"[-_.]+", "-", name).lower()
        if key in found or key in BUILD_ONLY:
            continue
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue                        # not needed on this operating system
        found[key] = dist
        for requirement in dist.requires or []:
            if "extra ==" not in requirement:
                queue.append(re.split(r"[ <>=!~;\[(]", requirement, maxsplit=1)[0])
    return found


def collect(target: Path, roots=ROOTS) -> list:
    """Return the names of packages for which no licence file was found."""
    out = target / "licenses"
    out.mkdir(parents=True, exist_ok=True)
    without = []
    for key, dist in sorted(installed_tree(roots).items()):
        files = [f for f in dist.files or [] if WANTED.search(f.name)
                 and f.suffix.lower() not in (".py", ".pyc")]
        for index, file in enumerate(files):
            source = Path(file.locate())
            if source.is_file():
                shutil.copyfile(source, out / f"{key}-{index}-{source.name}")
        if not files:
            info = dist.metadata
            (out / f"{key}.txt").write_text(
                f"{info['Name']} {dist.version}\nLicence: "
                f"{info.get('License-Expression') or info.get('License') or 'see project page'}\n"
                f"Home page: {info.get('Home-page') or info.get('Project-URL') or ''}\n",
                encoding="utf-8")
            without.append(key)
    for candidate in (Path(sys.base_prefix) / "LICENSE.txt",
                      Path(sys.base_prefix) / "LICENSE"):
        if candidate.is_file():
            shutil.copyfile(candidate, out / "python-LICENSE.txt")
            break
    else:
        without.append("python")
    return without


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    missing = collect(folder)
    print(f"Licence texts copied to {folder / 'licenses'}")
    if missing:
        print("Add the full licence text by hand for:", ", ".join(missing))
