"""نموذجا قارئ «ورقة» لوقت البناء: يُنزَّلان مرّةً إلى models/waraqa من نسخةٍ مثبَّتة، وتُطابَق بصمةُ كلٍّ منهما.
لا يستدعيه البرنامجُ أبدًا ولا يدخل فيه؛ فبُغية لا تنزّل شيئًا. (رخصة النموذجين Apache-2.0)"""
import hashlib
import pathlib
import sys
import urllib.request

BASE = "https://huggingface.co/ieasybooks-org/waraqa/resolve/e4832897906b6de6fdbe4245653031ddc70ede33/"
FILES = {"v1.onnx": ("models/v1.onnx", "4b365feb518204c465543c94174d839234c07d3f00444d1ed9b7d963ee3b65d5"),
         "lines.onnx": ("book/lines.onnx", "6e58ad7b36ebe196f8dfabc26bb5a47e2dde247d8aba0c084149a00ef67af85e")}


def main() -> int:
    folder = pathlib.Path(__file__).resolve().parent / "models" / "waraqa"
    folder.mkdir(parents=True, exist_ok=True)
    for name, (path, want) in FILES.items():
        f = folder / name
        if f.is_file() and hashlib.sha256(f.read_bytes()).hexdigest() == want:
            continue
        data = urllib.request.urlopen(BASE + path, timeout=120).read()
        if hashlib.sha256(data).hexdigest() != want:
            print("✗ بصمةُ %s لا تطابق المثبَّتة، فلم يُحفظ." % name)
            return 1
        f.write_bytes(data)
    print("✓ نموذجا «ورقة» حاضران.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
