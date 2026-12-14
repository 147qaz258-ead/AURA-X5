"""AURA-X5 RDK X5 Offline Local LLM & Edge-Cloud Intent Router (Phase 3).

Connects to `hobot_llamacpp` (Qwen2.5-1.5B-Instruct-Q4 / InternVL2.5-1B) running locally
on RDK X5 8GB, and routes user intents between:
  - `local_privacy`: Privacy-sensitive topics (forced 100% offline on RDK X5)
  - `local_fast`: Casual chat, pet animation/turntable control, quick offline Q&A
  - `cloud_dsh`: Complex engineering tasks (code refactor, build debug, docs, git/shell) -> PC DSH Agent
"""
from dataclasses import dataclass, asdict
import json
import os
from typing import Any, Callable, Dict, Optional, Tuple
import urllib.error
import urllib.request


PRIVACY_INTENT_KEYWORDS: Tuple[str, ...] = (
    "密码", "银行", "私密", "隐私", "私钥", "token", "secret", "工资", "身份证", "password",
)

DSH_COMPLEX_KEYWORDS: Tuple[str, ...] = (
    "修复代码", "改代码", "重构", "写一个", "生成文档", "跑测试", "提交", "commit",
    "debug", "报错", "traceback", "编译", "部署", "整理日志", "看板", "taskboard",
    "分析仓库", "创建文件", "执行命令",
)


@dataclass
class RouteDecision:
    target: str            # "local_privacy" | "local_fast" | "cloud_dsh"
    reason: str
    allow_cloud: bool
    recommended_model: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class IntentRouter:
    """Fast deterministic edge-cloud router protecting privacy and minimizing latency."""

    def __init__(self, offline_only: bool = False):
        self.offline_only = offline_only

    def route(self, user_text: str, has_image: bool = False) -> RouteDecision:
        low = (user_text or "").strip().lower()
        if any(k in low for k in PRIVACY_INTENT_KEYWORDS):
            return RouteDecision(
                target="local_privacy",
                reason="privacy_keyword_forced_offline",
                allow_cloud=False,
                recommended_model="qwen2.5-1.5b-instruct-q4",
            )
        if self.offline_only:
            return RouteDecision(
                target="local_fast",
                reason="offline_mode_enforced",
                allow_cloud=False,
                recommended_model="internvl2.5-1b" if has_image else "qwen2.5-1.5b-instruct-q4",
            )
        if any(k in low for k in DSH_COMPLEX_KEYWORDS) or len(low) > 120:
            return RouteDecision(
                target="cloud_dsh",
                reason="complex_engineering_task",
                allow_cloud=True,
                recommended_model="dsh-agent",
            )
        return RouteDecision(
            target="local_fast",
            reason="quick_local_companion_reply",
            allow_cloud=False,
            recommended_model="internvl2.5-1b" if has_image else "qwen2.5-1.5b-instruct-q4",
        )


class LocalLLMUnavailableError(RuntimeError):
    """Raised when local hobot_llamacpp server is unreachable."""


class HobotLlamaClient:
    """Client for local `hobot_llamacpp` OpenAI-compatible HTTP server on RDK X5."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        timeout_sec: float = 20.0,
        transport: Optional[Callable[[str, Dict[str, str], Dict[str, Any], float], Dict[str, Any]]] = None,
    ):
        self.base_url = (
            base_url
            or os.environ.get("AURA_LOCAL_LLM_URL")
            or "http://127.0.0.1:8081/v1/chat/completions"
        ).strip()
        self.model = (
            model
            or os.environ.get("AURA_LOCAL_LLM_MODEL")
            or "qwen2.5-1.5b-instruct-q4"
        ).strip()
        self.timeout_sec = timeout_sec
        self._transport = transport or self._urllib_post

    @staticmethod
    def _urllib_post(url: str, headers: Dict[str, str], payload: Dict[str, Any], timeout: float) -> Dict[str, Any]:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def chat(
        self,
        user_text: str,
        system_prompt: str = "你是运行在 RDK X5 端侧的 AURA-X5 桌面陪伴助手，请用简洁温暖的中文回答（不超过 80 字）。",
        image_b64: Optional[str] = None,
        max_tokens: int = 160,
    ) -> str:
        if image_b64:
            user_content: Any = [
                {"type": "text", "text": user_text},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}},
            ]
        else:
            user_content = user_text

        payload = {
            "model": self.model,
            "temperature": 0.4,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
        }
        try:
            resp = self._transport(
                self.base_url,
                {"Content-Type": "application/json"},
                payload,
                self.timeout_sec,
            )
            return str(resp["choices"][0]["message"]["content"]).strip()
        except (urllib.error.URLError, TimeoutError, KeyError, IndexError, ValueError) as exc:
            raise LocalLLMUnavailableError(f"Local hobot_llamacpp unreachable at {self.base_url}: {exc}") from exc
