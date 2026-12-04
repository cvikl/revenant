import base64
import datetime
import functools
import importlib.util
import json
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

from . import contract

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROBE_PATH = os.path.join(ROOT, "internal", "research", "vision_probe.py")
ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent"
DEFAULT_MODEL = "gemini-3.8-flash"
PROMPT_VERSION = "revenant-1"
TIMEOUT_S = 90
MAX_OUTPUT_TOKENS = 8192
MODEL_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

PROMPT = """You are reading a crop of a historical USGS topographic map.
Report only features that are visually supported in this image, in these classes:
- quarry_gravel_pit: quarry or gravel pit (printed label or map symbol)
- mine: mine (printed label or map symbol)
- cemetery: cemetery (printed label or map symbol)
- oil_gas_well: oil or gas well (printed label or map symbol)

Rules:
- Do not infer safety, contamination, current condition, or whether anything physically disappeared.
- Do not report anything you cannot see in this image. If nothing qualifies, return an empty list.
- "label" is the text exactly as printed on the map, character for character, or null if the detection has no visible text.
- "box" is the normalized bounding box [x_min, y_min, x_max, y_max], values 0..1, origin top-left, of the visible evidence (the label text or symbol) you are citing. It is not the footprint of the real-world feature.
- "uncertainty" is "low", "medium" or "high" (how unsure you are that this detection is correct), and "uncertainty_reason" is one short sentence.
- Edges, legends and blank areas give no evidence. Do not guess.

Return JSON only, in this shape:
{"detections": [{"class": "<one of the classes>", "label": "<verbatim text or null>", "box": [0.0, 0.0, 0.0, 0.0], "uncertainty": "low|medium|high", "uncertainty_reason": "<short>"}]}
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


@functools.lru_cache(maxsize=1)
def _load_probe():
    if not os.path.isfile(PROBE_PATH):
        return None
    spec = importlib.util.spec_from_file_location("revenant_vision_probe", PROBE_PATH)
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    except Exception:
        return None
    return mod


def load_key():
    probe = _load_probe()
    if probe is not None and hasattr(probe, "load_key"):
        try:
            key, source = probe.load_key()
            if key:
                return key, source, "probe loader"
        except Exception:
            pass
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        v = os.environ.get(name, "").strip()
        if v:
            return v, "environment", "process environment"
    return None, None, None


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
        key, source, via = self.key_loader()
        return {"configured": bool(key), "credential_source": source, "model": self.model,
                "provider": "Google Gemini API", "prompt_version": PROMPT_VERSION}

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
            reading = contract.interpret(text, finish)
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
