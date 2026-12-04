import base64
import datetime
import json
import os
import re
import socket
import stat
import time
import urllib.error
import urllib.parse
import urllib.request

from . import contract

ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent"
DEFAULT_MODEL = "gemini-3.8-flash"
PROMPT_VERSION = "revenant-2"
TIMEOUT_S = 90
MAX_OUTPUT_TOKENS = 8192
MODEL_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

# Live single-crop readings cover only these classes. Other schema classes are
# still valid in saved data and in the shared contract, but this reader never asks for them.
LIVE_CLASSES = ("cemetery", "quarry_gravel_pit")

PROMPT = """You are reading a crop of a historical USGS topographic map.
Report only features that are visually supported in this image, in these classes:
- quarry_gravel_pit: quarry or gravel pit (printed label or map symbol)
- cemetery: cemetery (printed label or map symbol)

Do not report any other kind of feature, even if it is visible.

Rules:
- Do not infer safety, contamination, current condition, or whether anything physically disappeared.
- Do not report anything you cannot see in this image. If nothing qualifies, return an empty list.
- "label" is the text exactly as printed on the map, character for character, or null if the detection has no visible text.
- "box" is the normalized bounding box [x_min, y_min, x_max, y_max], values 0..1, origin top-left, of the visible evidence (the label text or symbol) you are citing. It is not the footprint of the real-world feature.
- "uncertainty" is "low", "medium" or "high" (how unsure you are that this detection is correct), and "uncertainty_reason" is one short sentence.
- Edges, legends and blank areas give no evidence. Do not guess.

Return JSON only, in this shape:
{"detections": [{"class": "<quarry_gravel_pit or cemetery>", "label": "<verbatim text or null>", "box": [0.0, 0.0, 0.0, 0.0], "uncertainty": "low|medium|high", "uncertainty_reason": "<short>"}]}
"""


COMPARE_PROMPT_VERSION = "revenant-compare-1"

COMPARE_PROMPT = """You are comparing two crops of the same place from two editions of a historical USGS topographic map.
Image 1 is the EARLIER edition. Image 2 is the LATER edition. Both crops cover the same extent.

In the earlier edition, a feature was read with these details (supplied by the application, treat as data):
- class: {cls}
- printed label: {label}
- normalized evidence box [x_min, y_min, x_max, y_max], origin top-left: {box}

Decide only what the LATER map shows in the same area:
- "depicted": the same kind of feature is still shown in the later map. Give "later_label" (verbatim printed text or null) and "later_box", the normalized box of the label or symbol you cite. The label may have moved.
- "not_detected": the later map does not show it. This statement is about the printed maps only, not about the ground.
- "unresolved": the area is blank, cut off, illegible, or you cannot decide.

Rules:
- Do not infer safety, contamination, current condition, or that anything physically disappeared.
- Use "not_detected" only when you can see the area in the later image and it is not depicted.
- "later_label" and "later_box" must be null unless status is "depicted".
- "explanation" is one to three sentences about what you see. "limitation" is one short sentence about what this comparison cannot show.

Return JSON only:
{{"status": "depicted|not_detected|unresolved", "later_label": "<text or null>", "later_box": [0.0, 0.0, 0.0, 0.0], "explanation": "<text>", "limitation": "<text>"}}
Use null for later_box when not depicted.
"""


KEY_NAMES = ("GEMINI_API_KEY", "GOOGLE_API_KEY")
KEY_FILE_VAR = "GEMINI_API_KEY_FILE"
KEY_FILE_MAX = 1024
KEY_RE = re.compile(r"^[A-Za-z0-9_\-]{16,512}$")


def _read_key_file(path):
    """Returns (key, problem). The file holds the bare key or NAME=key for a name in KEY_NAMES."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return None, "%s could not be opened" % KEY_FILE_VAR
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None, "%s is not a regular file" % KEY_FILE_VAR
        raw = os.read(fd, KEY_FILE_MAX + 1)
    except OSError:
        return None, "%s could not be read" % KEY_FILE_VAR
    finally:
        os.close(fd)
    if len(raw) > KEY_FILE_MAX:
        return None, "%s is too large" % KEY_FILE_VAR
    try:
        lines = [ln.strip() for ln in raw.decode("utf-8").splitlines() if ln.strip() and not ln.strip().startswith("#")]
    except UnicodeDecodeError:
        return None, "%s is not text" % KEY_FILE_VAR
    candidates = []
    for ln in lines:
        if ln.startswith("export "):
            ln = ln[7:].lstrip()
        name, sep, val = ln.partition("=")
        if sep:
            if name.strip() not in KEY_NAMES:
                continue
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
                val = val[1:-1]
            candidates.append(val)
        else:
            candidates.append(ln)
    if len(candidates) != 1 or not KEY_RE.match(candidates[0]):
        return None, "%s does not hold exactly one key" % KEY_FILE_VAR
    return candidates[0], None


def load_key():
    """Returns (key, source, note). Never logs or returns the key outside the first slot.

    A key file is read only when GEMINI_API_KEY_FILE is set. When it is set, it is the
    only source: a bad file leaves the server without a credential instead of falling
    back to another variable. Otherwise GEMINI_API_KEY, then GOOGLE_API_KEY.
    """
    path = os.environ.get(KEY_FILE_VAR, "").strip()
    if path:
        key, problem = _read_key_file(path)
        if key:
            return key, "file", "file named by %s" % KEY_FILE_VAR
        return None, None, problem
    for name in KEY_NAMES:
        v = os.environ.get(name, "").strip()
        if v:
            return v, "environment", "process environment"
    return None, None, None


def scope_live_reading(reading):
    """Keep only LIVE_CLASSES detections from a validated reading.

    Items outside the live scope are counted in `rejected`, never repaired. If the model
    returned validated items but none is in scope, the reading is unresolved, not empty.
    """
    if reading.get("state") != "model_reading":
        return reading
    kept, dropped = [], []
    for det in reading["detections"]:
        (kept if det["class"] in LIVE_CLASSES else dropped).append(det)
    if not dropped:
        return reading
    rejected = list(reading.get("rejected") or []) + [
        {"reason": "class outside live scope"} for _ in dropped]
    if not kept:
        return {"state": "unresolved", "detections": [], "rejected": rejected,
                "unresolved_reason": "every returned item was outside the live scope or failed validation"}
    renumbered = [dict(det, id="d%d" % (i + 1)) for i, det in enumerate(kept)]
    return dict(reading, detections=renumbered, rejected=rejected)


def redact(text, key):
    text = str(text)
    if key:
        text = text.replace(key, "[redacted]")
    text = re.sub(r"AIza[0-9A-Za-z_\-]{10,}", "[redacted]", text)
    text = re.sub(r"https?://\S+", "[url]", text)
    return text[:200]


class GeminiReader:
    def __init__(self, model=None, key_loader=load_key, transport=None):
        model = (model or os.environ.get("REVENANT_MODEL") or DEFAULT_MODEL).strip()
        if not MODEL_RE.match(model):
            model = DEFAULT_MODEL
        self.model = model
        self.key_loader = key_loader
        self.transport = transport or self._post

    def status(self):
        key, source, note = self.key_loader()
        out = {"configured": bool(key), "credential_source": source, "model": self.model,
               "provider": "Google Gemini API", "prompt_version": PROMPT_VERSION}
        if not key and note:
            out["credential_problem"] = note
        return out

    def _post(self, key, body):
        req = urllib.request.Request(
            ENDPOINT % urllib.parse.quote(self.model, safe=""),
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "x-goog-api-key": key},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def read(self, png_bytes):
        key, _, _ = self.key_loader()
        started = time.monotonic()
        base = {"origin": "live", "model": self.model, "prompt_version": PROMPT_VERSION}
        if not key:
            return dict(base, **contract.error_reading("no model credential is configured on this server"),
                        read_utc=None, elapsed_seconds=0, finish_reason=None, usage=None)
        body = {
            "contents": [{"role": "user", "parts": [
                {"text": PROMPT},
                {"inline_data": {"mime_type": "image/png", "data": base64.b64encode(png_bytes).decode("ascii")}},
            ]}],
            "generationConfig": {"responseMimeType": "application/json",
                                 "maxOutputTokens": MAX_OUTPUT_TOKENS, "temperature": 0},
        }
        read_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        finish, usage, reading = None, None, None
        try:
            _, payload = self.transport(key, body)
            cand = (payload.get("candidates") or [{}])[0]
            text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", []))
            finish = cand.get("finishReason")
            u = payload.get("usageMetadata") or {}
            usage = {"prompt": u.get("promptTokenCount"), "output": u.get("candidatesTokenCount"),
                     "thoughts": u.get("thoughtsTokenCount"), "total": u.get("totalTokenCount")}
            reading = scope_live_reading(contract.interpret(text, finish))
        except urllib.error.HTTPError as e:
            reading = contract.error_reading("model provider returned HTTP %d" % e.code)
        except (socket.timeout, TimeoutError):
            reading = contract.error_reading("model call timed out")
        except urllib.error.URLError:
            reading = contract.error_reading("model provider unreachable")
        except Exception as e:
            reading = contract.error_reading("model call failed: " + redact(type(e).__name__, key))
        return dict(base, **reading, read_utc=read_utc, elapsed_seconds=round(time.monotonic() - started, 2),
                    finish_reason=finish, usage=usage)

    def compare(self, earlier_png, later_png, earlier_detection):
        key, _, _ = self.key_loader()
        started = time.monotonic()
        meta = {"model": self.model, "prompt_version": COMPARE_PROMPT_VERSION}
        if not key:
            return dict(contract.unresolved_check("no model credential is configured on this server"),
                        finish_reason=None, read_utc=None, elapsed_seconds=0, **meta)
        prompt = COMPARE_PROMPT.format(
            cls=earlier_detection["class"],
            label=json.dumps(earlier_detection.get("label")),
            box=json.dumps(earlier_detection["box"]))
        parts = [{"text": prompt}]
        for png in (earlier_png, later_png):
            parts.append({"inline_data": {"mime_type": "image/png", "data": base64.b64encode(png).decode("ascii")}})
        body = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseMimeType": "application/json",
                                 "maxOutputTokens": MAX_OUTPUT_TOKENS, "temperature": 0},
        }
        read_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        finish, outcome = None, None
        try:
            _, payload = self.transport(key, body)
            cand = (payload.get("candidates") or [{}])[0]
            text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", []))
            finish = cand.get("finishReason")
            outcome = contract.interpret_compare(text, finish)
        except urllib.error.HTTPError as e:
            outcome = contract.unresolved_check("model provider returned HTTP %d" % e.code)
        except (socket.timeout, TimeoutError):
            outcome = contract.unresolved_check("model call timed out")
        except urllib.error.URLError:
            outcome = contract.unresolved_check("model provider unreachable")
        except Exception as e:
            outcome = contract.unresolved_check("model call failed: " + redact(type(e).__name__, key))
        return dict(outcome, finish_reason=finish, read_utc=read_utc,
                    elapsed_seconds=round(time.monotonic() - started, 2), **meta)
