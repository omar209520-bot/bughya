"""وصلةُ Claude الاختياريّة: ملفٌّ صغيرٌ مرفقٌ بالبرنامج (data/Bughya-Claude.mcpb) يركّبه المستخدم في تطبيق Claude بيده،
فيقرأ Claude مكتبتَه بأدوات البرنامج نفسها، للقراءة وحدها. لا يكتب هذا الملفُّ في إعدادات Claude شيئًا، ولا يتّصل بالإنترنت."""
import os
import pathlib
import subprocess

import common

FILE = common.APP_DATA / "Bughya-Claude.mcpb"


def info() -> dict:
    return {"ok": common.IS_WIN and FILE.is_file()}


def running() -> bool:
    """هل تطبيقُ Claude مفتوح؟ (إن كان مفتوحًا أهمل ملفَّ الوصلة). ويُميَّز بمجلّده من أدواتٍ أخرى اسمُها claude."""
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              "@(Get-Process claude -ErrorAction SilentlyContinue | Where-Object { $_.Path -match "
                              "'WindowsApps.Claude_|AnthropicClaude' }).Count"],
                             capture_output=True, text=True, timeout=20, creationflags=0x08000000).stdout
        return int(out.strip() or 0) > 0
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def open_(body: dict) -> dict:
    """يفتح ملفَّ الوصلة بتطبيق Claude فتظهر نافذةُ التركيب عنده. running: مفتوحٌ فيُطلب إغلاقُه أوّلًا (إلّا مع force)."""
    if not info()["ok"]:
        return {"error": "ملفُّ الوصلة غير موجود في هذه النسخة."}
    if not body.get("force") and running():
        return {"running": True}
    alias = pathlib.Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WindowsApps" / "claude-desktop.exe"
    try:
        if os.path.lexists(alias):
            subprocess.Popen([str(alias), str(FILE)], creationflags=0x00000008)
        else:
            os.startfile(str(FILE))
        return {"ok": True}
    except OSError:
        return {"error": "لم يُعثر على تطبيق Claude في هذا الجهاز. نصّبه أوّلًا، أو احفظ ملفّ الوصلة."}


def save(body: dict = None) -> dict:
    """ينسخ ملفَّ الوصلة إلى التنزيلات (لمن يركّبه من إعدادات Claude)."""
    if not info()["ok"]:
        return {"error": "ملفُّ الوصلة غير موجود في هذه النسخة."}
    folder = pathlib.Path.home() / "Downloads"
    folder.mkdir(exist_ok=True)
    p, data = folder / FILE.name, FILE.read_bytes()
    if not (p.is_file() and p.read_bytes() == data):
        i = 1
        while p.exists():
            i += 1
            p = folder / ("%s (%d)%s" % (FILE.stem, i, FILE.suffix))
        p.write_bytes(data)
    return {"name": p.name, "path": str(p)}
