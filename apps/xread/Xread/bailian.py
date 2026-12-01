"""JSON completion gateway for Alibaba Cloud Model Studio, OpenAI and Gemini."""
import json
import os
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


MODELS = ("deepseek-v4.1-flash", "qwen4-max", "kimi-k3.1-pro", "glm-5.3")
AUTO = "auto"
MODEL_CHOICES = (AUTO, *MODELS)
OPENAI_MODELS = ("gpt-6.2-sol", "gpt-6.2-astra", "gpt-4.1-mini")
GEMINI_MODELS = ("gemini-3.8-flash", "gemini-3.5-flash")
EXTERNAL_MODELS = (*OPENAI_MODELS, *GEMINI_MODELS)
ALL_MODEL_CHOICES = (*MODEL_CHOICES, *EXTERNAL_MODELS)
OPENAI_ENDPOINT = "https://api.openai.com/v1/chat/completions"
GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models"
DEFAULT_BASE = "https://dashscope.aliyuncs.com/compatible-mode/v1"


class GatewayError(ValueError):
    def __init__(self, message, *, switchable=False, auto_switchable=False, refusal=False):
        super().__init__(message)
        self.switchable = switchable
        self.auto_switchable = auto_switchable
        self.refusal = refusal


class Gateway:
    """Keep using the working model across every call in one job."""

    def __init__(self, key, preferred, on_switch=None, *, current=None):
        self.key = key
        self.automatic = preferred == AUTO
        choices = (preferred,) if preferred in EXTERNAL_MODELS else MODELS
        self.model = current if current in choices else (preferred if preferred in choices else choices[0])
        self.candidates = [model for model in choices if model not in (self.model, preferred)]
        self.on_switch = on_switch

    def advance(self, reason):
        if not self.candidates:
            return False
        previous = self.model
        self.model = self.candidates.pop(0)
        if self.on_switch:
            self.on_switch(previous, self.model, str(reason))
        return True

    def complete(self, system, payload, limit, *, required=None):
        while True:
            try:
                result = complete(self.key, self.model, system, payload, limit)
                if required:
                    field, kind = required
                    value = result.get(field)
                    if not isinstance(value, kind) or (kind is str and not value.strip()):
                        raise GatewayError("模型缺少任务所需的输出字段。", auto_switchable=True)
                return result
            except GatewayError as exc:
                if self.model in EXTERNAL_MODELS:
                    raise
                if not (exc.switchable or (self.automatic and exc.auto_switchable)):
                    raise
                if not self.advance(exc):
                    raise GatewayError(f"百炼候补模型均未能处理请求。最后一次返回为「{exc}」") from None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def configured_key():
    try:
        path = os.environ.get("XREAD_BAILIAN_KEY_FILE")
        value = os.environ.get("DASHSCOPE_API_KEY") or (
            Path(path).read_text(encoding="utf-8-sig").strip() if path else "")
    except (OSError, UnicodeError):
        return ""
    return value if re.fullmatch(r"[!-~]{8,8192}", value) else ""


def configured_external_key(variable, path_variable, pattern):
    try:
        path = os.environ.get(path_variable)
        value = os.environ.get(variable) or (
            Path(path).read_text(encoding="utf-8-sig") if path else "")
    except (OSError, UnicodeError):
        return ""
    match = re.fullmatch(rf"""(?:{variable}\s*=\s*)?["']?({pattern})["']?""", value.strip())
    return match[1] if match else ""


def configured_openai_key():
    return configured_external_key("OPENAI_API_KEY", "XREAD_OPENAI_KEY_FILE", r"sk-[A-Za-z0-9_-]{8,}")


def configured_gemini_key():
    return configured_external_key("GEMINI_API_KEY", "XREAD_GEMINI_KEY_FILE",
                                   r"(?:AIza[A-Za-z0-9_-]{25,}|AQ\.[A-Za-z0-9_-]{20,})")


def endpoint():
    base = os.environ.get("DASHSCOPE_BASE_URL", DEFAULT_BASE).rstrip("/")
    url = urlsplit(base)
    legacy = {"dashscope.aliyuncs.com", "dashscope-intl.aliyuncs.com", "dashscope-us.aliyuncs.com",
              "cn-hongkong.dashscope.aliyuncs.com"}
    if (url.scheme != "https" or url.username or url.password or url.query or url.fragment
            or url.port not in (None, 443) or url.path != "/compatible-mode/v1"
            or (url.hostname not in legacy and not re.fullmatch(r"[a-z0-9-]+\.(?:cn-beijing|cn-hongkong|ap-southeast-1)\.maas\.aliyuncs\.com", url.hostname or ""))):
        raise GatewayError("百炼服务地址配置无效。")
    return base + "/chat/completions"


def request_for(key, model, system, payload, limit):
    text = json.dumps(payload, ensure_ascii=False)
    if model in GEMINI_MODELS:
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": text}]}],
            "generationConfig": {"maxOutputTokens": limit, "responseMimeType": "application/json",
                                 "thinkingConfig": {"thinkingLevel": "LOW"}},
        }
        return Request(f"{GEMINI_ENDPOINT}/{model}:generateContent", json.dumps(body).encode(),
                       {"x-goog-api-key": key, "Content-Type": "application/json"})
    openai = model in OPENAI_MODELS
    body = {
        "model": model, "stream": False, ("max_completion_tokens" if openai else "max_tokens"): limit,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": text}],
        "response_format": {"type": "json_object"},
    }
    if not openai and model != "glm-5.3":
        body["enable_thinking"] = False
    if model.startswith("gpt-6.2-"):
        body["reasoning_effort"] = "low"
    return Request(OPENAI_ENDPOINT if openai else endpoint(), json.dumps(body).encode(),
                   {"Authorization": "Bearer " + key, "Content-Type": "application/json"})


def response_text(reply, provider):
    if provider == "Gemini":
        candidates = reply.get("candidates", [])
        choice = candidates[0] if candidates else {}
        finish = choice.get("finishReason")
        if reply.get("promptFeedback", {}).get("blockReason") or finish in {
            "SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "MODEL_ARMOR"
        }:
            raise GatewayError("Gemini 内容过滤或模型拒绝，未返回正文。", refusal=True)
        if finish == "STOP":
            return "".join(part.get("text","") for part in choice["content"]["parts"] if not part.get("thought"))
    else:
        choice = reply["choices"][0]
        finish = choice.get("finish_reason")
        if finish in ("content_filter", "sensitive") or choice["message"].get("refusal"):
            raise GatewayError(f"{provider} 内容过滤或模型拒绝，未返回正文。", refusal=True)
        if finish == "stop":
            return choice["message"]["content"]
    raise GatewayError("网关输出被截断或未完成。", auto_switchable=True)


def complete(key, model, system, payload, limit):
    if model not in (*MODELS, *EXTERNAL_MODELS):
        raise GatewayError("请选择列表中的模型。")
    provider = "OpenAI" if model in OPENAI_MODELS else "Gemini" if model in GEMINI_MODELS else "百炼"
    if not isinstance(key, str) or not re.fullmatch(r"[!-~]{8,8192}", key):
        raise GatewayError(f"请配置有效的 {provider} API Key。")
    req = request_for(key, model, system, payload, limit)
    try:
        with build_opener(NoRedirect()).open(req, timeout=110) as response:
            reply = json.loads(response.read(512 * 1024))
        content = json.loads(response_text(reply, provider))
        if not isinstance(content, dict):
            raise ValueError
        return content
    except GatewayError:
        raise
    except HTTPError as exc:
        code = ""
        try:
            data = json.loads(exc.read(8192))
            data = data.get("error", data)
            code = data.get("code", "")
        except (OSError, ValueError, AttributeError):
            pass
        error = {401: f"{provider} 未接受该 API Key（HTTP 401）。",
                 403: f"{provider} 拒绝了当前模型请求（HTTP 403）。",
                 404: f"{provider} 当前无法访问所选模型（HTTP 404）。",
                 429: f"{provider} 额度或调用频率达到限制（HTTP 429）。"}
        if provider == "百炼" and code == "AllocationQuota.FreeTierOnly":
            error[403] = "当前百炼账户仅允许使用免费额度，百炼拒绝了该模型请求。"
        if provider == "OpenAI" and code == "insufficient_quota":
            error[429] = "OpenAI API 额度不足（HTTP 429）。"
        switchable = exc.code in (403, 404, 429, 502, 503, 504) or code in ("ModelNotFound", "InvalidModel")
        raise GatewayError(error.get(exc.code, f"{provider} 请求失败（HTTP {exc.code}）。"),
                           switchable=switchable) from None
    except TimeoutError:
        raise GatewayError(f"{provider} 模型响应超时。", auto_switchable=True) from None
    except (URLError, OSError):
        raise GatewayError(f"连接 {provider} 中断，请稍后重试。", auto_switchable=True) from None
    except (ValueError, IndexError, KeyError, TypeError):
        raise GatewayError(f"{provider} 返回的数据不符合 JSON 格式。", auto_switchable=True) from None
