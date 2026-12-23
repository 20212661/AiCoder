"""Strip ANSI colours and mask private paths from a raw pytest / npm / mvn output.

    python sanitize_output.py <raw.txt> <out.txt>

The raw file is deleted afterwards: only the masked copy is kept.
"""
import os
import re
import sys
import tempfile
from pathlib import Path

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def private_pairs():
    home = str(Path.home())
    pairs = [
        (sys.executable, "<python>"),
        (str(Path(getattr(sys, "_base_executable", sys.executable)).parent), "<sys-python>"),
        (os.getcwd(), "<repo>"),
        (home, "<home>"),
        (tempfile.gettempdir(), "<tmp>"),
        (os.environ.get("USERNAME") or os.environ.get("USER") or "", "<user>"),
        (os.environ.get("COMPUTERNAME", ""), "<host>"),
        (os.environ.get("JAVA_HOME", ""), "<jdk>"),
    ]
    return sorted(((raw, token) for raw, token in pairs if raw and len(raw) > 3),
                  key=lambda pair: -len(pair[0]))


def mask(text):
    for raw, token in private_pairs():
        for form in (raw, raw.replace("\\", "/"), raw.replace("\\", "\\\\")):
            text = text.replace(form, token)
    return text


def main():
    raw, out = Path(sys.argv[1]), Path(sys.argv[2])
    text = raw.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    text = mask(ANSI.sub("", text))
    leaks = [r for r, _ in private_pairs() if r in text]
    assert not leaks, f"would leak private paths: {leaks!r}"
    out.write_text(text, encoding="utf-8", newline="\n")
    raw.unlink()
    print("wrote", out.name, "|", [line for line in text.splitlines() if " passed" in line or " failed" in line][-1:])


if __name__ == "__main__":
    main()
