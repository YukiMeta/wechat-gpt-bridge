"""Offline local image OCR for Vault search indexing.

Zero network calls, zero model APIs, and zero persistent temporary files.
Uses Apple Vision Framework on macOS (via JXA/osascript, no Xcode required),
or optional local `tesseract` on Linux if installed.
"""
from __future__ import annotations

import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import tempfile

MAX_OCR_IMAGE_BYTES = 20 * 1024**2
MAX_OCR_CHARS = 8000
DEFAULT_OCR_TIMEOUT = 15

_JXA_VISION_SCRIPT = r"""
ObjC.import('Foundation');
ObjC.import('Vision');

function run(argv) {
  if (!argv || argv.length < 1) return '';
  var path = argv[0];
  var url = $.NSURL.fileURLWithPath(path);
  var handler = $.VNImageRequestHandler.alloc.initWithURLOptions(url, $({}));
  var request = $.VNRecognizeTextRequest.alloc.init;
  request.recognitionLevel = $.VNRequestTextRecognitionLevelAccurate;
  request.usesLanguageCorrection = true;
  request.recognitionLanguages = $(['zh-Hans', 'zh-Hant', 'en-US']);
  var error = Ref();
  var ok = handler.performRequestsError($([request]), error);
  if (!ok) return '';
  var results = request.results;
  if (!results) return '';
  var out = [];
  var count = results.count;
  for (var i = 0; i < count; i++) {
    var obs = results.objectAtIndex(i);
    var cands = obs.topCandidates(1);
    if (cands && cands.count > 0) {
      out.push(ObjC.unwrap(cands.objectAtIndex(0).string));
    }
  }
  return out.join('\n');
}
"""


def _clean_ocr_text(text: str, max_chars: int = MAX_OCR_CHARS) -> str:
    if not isinstance(text, str):
        return ""
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", " ", text)
    lines = [" ".join(line.split()) for line in cleaned.splitlines()]
    joined = "\n".join(line for line in lines if line)
    return joined[:max_chars].strip()


def _detect_suffix(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    return ".img"


def extract_image_text(data: bytes, *, max_chars: int = MAX_OCR_CHARS,
                       timeout: float = DEFAULT_OCR_TIMEOUT,
                       run=subprocess.run, host_os: str | None = None) -> str:
    """Best-effort offline OCR returning clean text or '' when unavailable."""
    if not isinstance(data, (bytes, bytearray)) or not data or len(data) > MAX_OCR_IMAGE_BYTES:
        return ""
    target_os = platform.system() if host_os is None else host_os
    if target_os == "Darwin":
        if not shutil.which("osascript"):
            return ""
        cmd_builder = lambda img_path: ["osascript", "-l", "JavaScript", "-e", _JXA_VISION_SCRIPT, str(img_path)]
    else:
        tesseract = shutil.which("tesseract")
        if not tesseract:
            return ""
        cmd_builder = lambda img_path: [tesseract, str(img_path), "stdout", "-l", "chi_sim+eng", "--psm", "6"]

    with tempfile.TemporaryDirectory(prefix="vault-ocr-") as folder:
        root = Path(folder)
        os.chmod(root, 0o700)
        image_path = root / ("input" + _detect_suffix(bytes(data)))
        fd = os.open(image_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
        except BaseException:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        try:
            result = run(
                cmd_builder(image_path),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired, ValueError):
            return ""
        if result.returncode != 0:
            return ""
        return _clean_ocr_text(result.stdout or "", max_chars=max_chars)
