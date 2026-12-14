"""AURA-X5 PC Host Multimodal VLM Vision Engine (Phase 1).

Features:
  - Strict local privacy firewall (blocks sensitive windows before any network call)
  - OpenAI-compatible multimodal chat completions (defaults to Zhipu free `glm-4v-flash`)
  - Structured JSON output contract: scene, title, summary, memory_note, proactive_action,
    pet_mood, dispatch_to_dsh, dsh_task_prompt
  - Zero hardcoded API keys: credentials injected strictly via environment variables
"""
from dataclasses import dataclass, asdict, field
import base64
import io
import json
import os
import re
from typing import Any, Callable, Dict, Optional, Tuple
import urllib.error
import urllib.request


SENSITIVE_WINDOW_KEYWORDS: Tuple[str, ...] = (
    "1password",
    "bitwarden",
    "keepass",
    "password",
    "passkey",
    "secret",
    "private key",
    "密码",
    "支付",
    "收银台",
    "网银",
    "alipay",
    "wechat pay",
    "bank",
    "uac",
    "注册表",
    "registry editor",
    "锁屏",
    "windows 安全",
    "微信",
    "wechat",
)

ALLOWED_MOODS = ("idle", "working", "happy", "thinking", "sleeping", "privacy", "surprised")
ALLOWED_ACTIONS = (
    "notify_only",
    "copy_clipboard",
    "hid_ctrl_s",
    "focus_break",
    "inspect_error",
    "summarize_page",
    "dispatch_dsh",
)

DEFAULT_ZHIPU_URL = "https://open.bigmodel.cn/api/paas/v4/chat/completions"
DEFAULT_ZHIPU_MODEL = "glm-4v-flash"

SYSTEM_PROMPT = (
    "你是 AURA-X5 桌面主动具身助手的视觉语义理解模块。"
    "根据用户当前 Windows 桌面截图与活动窗口标题，判断用户正在做什么，"
    "并仅返回一个合法 JSON 对象（不要输出任何额外解释或 markdown 代码块），包含以下字段：\n"
    '- "scene": 简短英文场景标签，如 "coding" / "debugging" / "reading" / "cad_design" / "writing" / "browsing" / "idle"\n'
    '- "title": 中文卡片标题，不超过 24 字\n'
    '- "summary": 中文语义摘要，描述画面核心内容或报错原因，不超过 90 字\n'
    '- "memory_note": 值得记入今日工作记忆的一句话（不超过 60 字）\n'
    '- "proactive_action": 对象 {"action_type": "notify_only|copy_clipboard|hid_ctrl_s|focus_break|inspect_error|summarize_page|dispatch_dsh", '
    '"label": "按钮中文文案(<=10字)", "clipboard_text": "若建议复制修复命令或摘要则填写，否则为空字符串"}\n'
    '- "pet_mood": 桌宠表情，必须是 "idle" / "working" / "happy" / "thinking" / "sleeping" / "surprised" 之一\n'
    '- "dispatch_to_dsh": 布尔值，若检测到复杂报错/需要后台编写或整理文档时为 true，否则 false\n'
    '- "dsh_task_prompt": 若 dispatch_to_dsh 为 true，填写交给 DSH Agent 的明确中文任务指令，否则为空字符串'
)


def is_sensitive_window(window_title: str) -> bool:
    """Return True if window title matches the local privacy blocklist."""
    low = (window_title or "").strip().lower()
    if not low:
        return False
    return any(k in low for k in SENSITIVE_WINDOW_KEYWORDS)


def encode_image_b64(img_or_bytes: Any, max_size: Tuple[int, int] = (1280, 720), quality: int = 78) -> str:
    """Encode a PIL Image or raw JPEG/PNG bytes to base64 string."""
    if isinstance(img_or_bytes, str):
        return img_or_bytes
    if isinstance(img_or_bytes, (bytes, bytearray)):
        return base64.b64encode(bytes(img_or_bytes)).decode("ascii")
    # Duck-typed PIL.Image
    img = img_or_bytes.copy()
    if hasattr(img, "thumbnail"):
        img.thumbnail(max_size)
    if getattr(img, "mode", "RGB") != "RGB":
        img = img.convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _extract_json_object(text: str) -> Dict[str, Any]:
    """Extract JSON object from raw model text (supports fenced ```json blocks)."""
    cleaned = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
    if fence:
        cleaned = fence.group(1).strip()
    else:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            cleaned = cleaned[start : end + 1]
    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise ValueError("VLM response JSON root must be an object")
    return parsed


@dataclass
class ProactiveActionSpec:
    action_type: str = "notify_only"
    label: str = "好的"
    clipboard_text: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class VLMAnalysisResult:
    scene: str
    title: str
    summary: str
    memory_note: str
    proactive_action: ProactiveActionSpec = field(default_factory=ProactiveActionSpec)
    pet_mood: str = "idle"
    dispatch_to_dsh: bool = False
    dsh_task_prompt: str = ""
    privacy_blocked: bool = False
    provider: str = "local_heuristic"
    model: str = ""
    error: str = ""

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["proactive_action"] = self.proactive_action.to_dict()
        return data


def _normalize_result(raw: Dict[str, Any], window_title: str, provider: str, model: str) -> VLMAnalysisResult:
    scene = str(raw.get("scene") or "general").strip()[:32]
    title = str(raw.get("title") or f"桌面动态：{window_title[:16]}").strip()[:32]
    summary = str(raw.get("summary") or "已记录当前桌面上下文。").strip()[:120]
    memory_note = str(raw.get("memory_note") or summary[:60]).strip()[:100]

    raw_action = raw.get("proactive_action")
    if not isinstance(raw_action, dict):
        raw_action = {}
    act_type = str(raw_action.get("action_type") or "notify_only").strip()
    if act_type not in ALLOWED_ACTIONS:
        act_type = "notify_only"
    act_label = str(raw_action.get("label") or "好的").strip()[:16]
    clip_text = str(raw_action.get("clipboard_text") or "").strip()[:2000]

    mood = str(raw.get("pet_mood") or "working").strip().lower()
    if mood not in ALLOWED_MOODS:
        mood = "working"

    dispatch = bool(raw.get("dispatch_to_dsh", False))
    dsh_prompt = str(raw.get("dsh_task_prompt") or "").strip()[:400]
    if dispatch and not dsh_prompt:
        dsh_prompt = f"针对窗口「{window_title[:40]}」的问题：{summary}"

    return VLMAnalysisResult(
        scene=scene,
        title=title,
        summary=summary,
        memory_note=memory_note,
        proactive_action=ProactiveActionSpec(
            action_type=act_type,
            label=act_label,
            clipboard_text=clip_text,
        ),
        pet_mood=mood,
        dispatch_to_dsh=dispatch,
        dsh_task_prompt=dsh_prompt,
        privacy_blocked=False,
        provider=provider,
        model=model,
    )


def heuristic_analyze(window_title: str, diff_ratio: float = 0.0, reason: str = "") -> VLMAnalysisResult:
    """Deterministic local fallback when VLM API key is unset or network is offline."""
    win_low = (window_title or "").lower()
    if any(k in win_low for k in ("error", "traceback", "failed", "报错", "异常", "powershell", "terminal", "cmd")):
        return VLMAnalysisResult(
            scene="debugging",
            title="终端有新动态，已记录线索",
            summary=f"排错小助手已在「{window_title[:20]}」记下现场变化（画面变动 {diff_ratio*100:.1f}%），可派给 DSH 协助排查。",
            memory_note=f"在 {window_title[:24]} 排查终端/报错输出",
            proactive_action=ProactiveActionSpec(
                action_type="inspect_error",
                label="记录并排查",
                clipboard_text="",
            ),
            pet_mood="thinking",
            dispatch_to_dsh=True,
            dsh_task_prompt=f"请协助检查当前终端窗口「{window_title[:40]}」中的最新构建或运行异常。",
            provider="local_heuristic",
            error=reason,
        )
    if any(k in win_low for k in ("code", "kicad", "easyeda", "antigravity", "pycharm", "vscode", "bambu", "solidworks")):
        return VLMAnalysisResult(
            scene="coding",
            title=f"专注创作：{window_title[:16]}",
            summary="工程小助手发现你正在密集编辑代码/设计文件，已写入今日记忆，需要顺手按一下保存吗？",
            memory_note=f"在 {window_title[:24]} 进行开发/设计修改",
            proactive_action=ProactiveActionSpec(
                action_type="hid_ctrl_s",
                label="顺手保存",
                clipboard_text="",
            ),
            pet_mood="working",
            dispatch_to_dsh=False,
            provider="local_heuristic",
            error=reason,
        )
    if any(k in win_low for k in ("chrome", "edge", "firefox", "pdf", "notion", "obsidian", "文档", "arxiv", "github")):
        return VLMAnalysisResult(
            scene="reading",
            title=f"正在研读：{window_title[:16]}",
            summary="速读小秘书已把这篇资料记入今日记忆时间线，随时可以按关键词回溯哦~",
            memory_note=f"查阅资料：{window_title[:28]}",
            proactive_action=ProactiveActionSpec(
                action_type="summarize_page",
                label="记入笔记",
                clipboard_text="",
            ),
            pet_mood="happy",
            dispatch_to_dsh=False,
            provider="local_heuristic",
            error=reason,
        )
    return VLMAnalysisResult(
        scene="general",
        title=f"记一笔：{window_title[:18]}",
        summary="记忆管家已将你刚才的桌面动态归档进今日时间线，有事随时叫我~",
        memory_note=f"桌面活动：{window_title[:28]}",
        proactive_action=ProactiveActionSpec(action_type="notify_only", label="收到"),
        pet_mood="idle",
        dispatch_to_dsh=False,
        provider="local_heuristic",
        error=reason,
    )


class VLMVisionClient:
    """OpenAI-compatible multimodal VLM reader with local privacy firewall."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        timeout_sec: float = 15.0,
        transport: Optional[Callable[[str, Dict[str, str], Dict[str, Any], float], Dict[str, Any]]] = None,
    ):
        self.api_key = (
            api_key
            or os.environ.get("ZHIPU_API_KEY")
            or os.environ.get("AURA_VLM_API_KEY")
            or os.environ.get("OPENAI_API_KEY")
            or ""
        ).strip()
        self.base_url = (
            base_url
            or os.environ.get("AURA_VLM_BASE_URL")
            or DEFAULT_ZHIPU_URL
        ).strip()
        self.model = (
            model
            or os.environ.get("AURA_VLM_MODEL")
            or DEFAULT_ZHIPU_MODEL
        ).strip()
        self.timeout_sec = timeout_sec
        self._transport = transport or self._urllib_post_json
        self.last_error: str = ""

    @property
    def is_configured(self) -> bool:
        return bool(self.api_key)

    @property
    def provider_name(self) -> str:
        if "bigmodel.cn" in self.base_url:
            return "zhipu"
        return "openai_compat"

    @staticmethod
    def _urllib_post_json(url: str, headers: Dict[str, str], payload: Dict[str, Any], timeout: float) -> Dict[str, Any]:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def build_request_payload(self, window_title: str, image_b64: str, diff_ratio: float = 0.0) -> Dict[str, Any]:
        user_text = (
            f"当前活动窗口标题：{window_title or 'Desktop'}\n"
            f"画面变化比例：{diff_ratio * 100:.1f}%\n"
            "请结合截图分析用户正在做什么，并按系统要求的 JSON 格式返回。"
        )
        return {
            "model": self.model,
            "temperature": 0.2,
            "max_tokens": 360,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": user_text},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"},
                        },
                    ],
                },
            ],
        }

    def analyze_screen(
        self,
        window_title: str,
        image_b64: Optional[str] = None,
        diff_ratio: float = 0.0,
    ) -> VLMAnalysisResult:
        """Analyze desktop frame with mandatory privacy firewall before any external API call."""
        if is_sensitive_window(window_title):
            return VLMAnalysisResult(
                scene="privacy",
                title="隐私保护已开启",
                summary="检测到敏感窗口，已本地拦截画面，零外传并自动侧身回避。",
                memory_note="",
                proactive_action=ProactiveActionSpec(action_type="notify_only", label="已回避"),
                pet_mood="privacy",
                dispatch_to_dsh=False,
                privacy_blocked=True,
                provider="privacy_guard",
            )

        if not self.api_key or not image_b64:
            reason = "missing_api_key" if not self.api_key else "missing_image"
            self.last_error = reason
            return heuristic_analyze(window_title, diff_ratio, reason=reason)

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }
        payload = self.build_request_payload(window_title, image_b64, diff_ratio)
        try:
            resp = self._transport(self.base_url, headers, payload, self.timeout_sec)
            content = resp["choices"][0]["message"]["content"]
            if isinstance(content, list):
                content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
            parsed = _extract_json_object(str(content))
            self.last_error = ""
            return _normalize_result(parsed, window_title, self.provider_name, self.model)
        except (urllib.error.URLError, TimeoutError, KeyError, IndexError, ValueError, json.JSONDecodeError) as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            return heuristic_analyze(window_title, diff_ratio, reason=self.last_error)
