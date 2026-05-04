from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RUNTIME_ROOT = REPO_ROOT / "runtime"
_DISCUSSION_MODEL = "claude-haiku-4-5-20251001"
_DEEPSEEK_DISCUSSION_MODEL = "deepseek-v4-flash"
_DISCUSSION_MAX_TOKENS = 2048
_ACTIVE_STATUSES = {"active", "elite", "rookie"}
_DISCUSSION_AWARD = 2000


class DiscussionEngine:
    def __init__(self, runtime_root: str | Path = DEFAULT_RUNTIME_ROOT) -> None:
        self.runtime_root = Path(runtime_root)

    def _selection_runtime_root(self) -> Path:
        if self.runtime_root.name == "selection_agents":
            return self.runtime_root
        return self.runtime_root / "selection_agents"

    def _league_root(self) -> Path:
        direct = self.runtime_root / "league"
        nested = self._selection_runtime_root() / "league"
        if (nested / "registry.json").exists() or not (direct / "registry.json").exists():
            return nested
        return direct

    def _read_json(self, path: Path, default: Any) -> Any:
        if not path.exists():
            return default
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return default

    def _write_json(self, path: Path, payload: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def _load_registry(self) -> list[dict[str, Any]]:
        data = self._read_json(self._league_root() / "registry.json", [])
        if isinstance(data, list):
            return data
        if isinstance(data, dict) and "agents" in data:
            return list(data["agents"])
        if isinstance(data, dict):
            return list(data.values())
        return []

    def _save_registry(self, profiles: list[dict[str, Any]]) -> None:
        registry_dict = {p["agent_id"]: p for p in profiles if p.get("agent_id")}
        self._write_json(self._league_root() / "registry.json", registry_dict)

    def _load_notebook_entries(self, agent_id: str, days: int = 7) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        today = date.today()
        for offset in range(days):
            date_str = (today - timedelta(days=offset)).isoformat()
            path = self.runtime_root / "shared_notebook" / "entries" / date_str / f"{agent_id}.json"
            entry = self._read_json(path, None)
            if isinstance(entry, dict):
                entries.append(entry)
        return entries

    def _resolve_llm_provider(self) -> str:
        provider = str(os.environ.get("WYCKOFF_DISCUSSION_PROVIDER") or "").strip().lower()
        if provider:
            return provider
        if os.environ.get("DEEPSEEK_API_KEY") and not os.environ.get("ANTHROPIC_API_KEY"):
            return "deepseek"
        return "anthropic"

    def _call_llm(self, system: str, user: str) -> str:
        provider = self._resolve_llm_provider()
        if provider in {"deepseek", "deepseek-openai", "openai-compatible"}:
            return self._call_deepseek(system, user)
        if provider != "anthropic":
            raise RuntimeError(f"Unsupported WYCKOFF_DISCUSSION_PROVIDER: {provider}")
        return self._call_anthropic(system, user)

    def _call_anthropic(self, system: str, user: str) -> str:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise RuntimeError("ANTHROPIC_API_KEY is not set")

        import anthropic

        client = anthropic.Anthropic()
        message = client.messages.create(
            model=_DISCUSSION_MODEL,
            max_tokens=_DISCUSSION_MAX_TOKENS,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        return str(message.content[0].text)

    def _call_deepseek(self, system: str, user: str) -> str:
        api_key = os.environ.get("DEEPSEEK_API_KEY")
        if not api_key:
            raise RuntimeError("DEEPSEEK_API_KEY is not set")

        base_url = str(os.environ.get("DEEPSEEK_BASE_URL") or "https://api.deepseek.com").rstrip("/")
        model = str(os.environ.get("WYCKOFF_DISCUSSION_MODEL") or _DEEPSEEK_DISCUSSION_MODEL)
        try:
            max_tokens = int(os.environ.get("WYCKOFF_DISCUSSION_MAX_TOKENS") or _DISCUSSION_MAX_TOKENS)
        except ValueError:
            max_tokens = _DISCUSSION_MAX_TOKENS
        thinking_mode = str(os.environ.get("WYCKOFF_DISCUSSION_THINKING") or "disabled").strip().lower()
        if thinking_mode not in {"enabled", "disabled"}:
            thinking_mode = "disabled"

        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
            "thinking": {"type": thinking_mode},
        }
        request = urllib.request.Request(
            f"{base_url}/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                body = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read().decode("utf-8")
            except Exception:
                body = str(exc)
            raise RuntimeError(f"DeepSeek API request failed: {body[:500]}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"DeepSeek API request failed: {exc.reason}") from exc

        data = json.loads(body)
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("DeepSeek API returned no choices")
        message = dict(choices[0].get("message") or {})
        content = message.get("content")
        if isinstance(content, list):
            text_parts = [
                str(part.get("text") or "")
                for part in content
                if isinstance(part, dict)
            ]
            content = "".join(text_parts)
        if not content:
            raise RuntimeError("DeepSeek API returned empty content")
        return str(content)

    def _parse_json_or_default(self, raw_text: str, default: Any) -> Any:
        try:
            return json.loads(raw_text)
        except Exception:
            return default

    def _append_absorbed_insights(self, agent_id: str, absorbed: list[Any]) -> None:
        if not absorbed:
            return
        insights_path = self.runtime_root / "agent_skills" / agent_id / "absorbed_insights.json"
        existing = self._read_json(insights_path, [])
        if not isinstance(existing, list):
            existing = []
        existing.extend(str(item) for item in absorbed)
        self._write_json(insights_path, existing)

    def _append_discussion_memory(
        self,
        agent_id: str,
        *,
        discussion_date: str,
        response: dict[str, Any],
        suggestions: list[Any],
    ) -> None:
        memory_path = self.runtime_root / "agent_skills" / agent_id / "discussion_memory.json"
        existing = self._read_json(memory_path, {})
        if not isinstance(existing, dict):
            existing = {}
        memory: dict[str, Any] = {
            "agent_id": agent_id,
            "absorbed": list(existing.get("absorbed") or []),
            "rejected": list(existing.get("rejected") or []),
            "will_try": list(existing.get("will_try") or []),
            "open_hypotheses": list(existing.get("open_hypotheses") or []),
            "last_discussion_date": discussion_date,
        }
        suggestion_items = [str(item) for item in suggestions if str(item).strip()]
        if suggestion_items:
            memory["last_suggestions"] = [
                {"date": discussion_date, "text": item}
                for item in suggestion_items
            ]

        for key in ("absorbed", "rejected"):
            for item in response.get(key) or []:
                text = str(item).strip()
                if text:
                    memory[key].append(
                        {
                            "date": discussion_date,
                            "text": text,
                            "source": "weekly_discussion",
                        }
                    )

        will_try_raw = response.get("will_try")
        will_try_items = will_try_raw if isinstance(will_try_raw, list) else [will_try_raw]
        for item in will_try_items:
            text = str(item or "").strip()
            if not text:
                continue
            entry = {
                "date": discussion_date,
                "text": text,
                "status": "pending",
                "source": "weekly_discussion",
            }
            memory["will_try"].append(entry)
            memory["open_hypotheses"].append(
                {
                    "date": discussion_date,
                    "hypothesis": text,
                    "status": "open",
                    "source": "weekly_discussion",
                }
            )

        for key in ("absorbed", "rejected", "will_try", "open_hypotheses"):
            memory[key] = memory[key][-50:]
        self._write_json(memory_path, memory)

    def _append_discussion_awards(self, participating_ids: list[str], today_str: str) -> None:
        awards_path = self._league_root() / "discussion_awards.jsonl"
        awards_path.parent.mkdir(parents=True, exist_ok=True)
        with awards_path.open("a", encoding="utf-8") as fh:
            for agent_id in participating_ids:
                award_entry = {
                    "agent_id": agent_id,
                    "date": today_str,
                    "amount": _DISCUSSION_AWARD,
                }
                fh.write(json.dumps(award_entry, ensure_ascii=False) + "\n")

    def _apply_discussion_award(
        self,
        profiles: list[dict[str, Any]],
        participating_ids: set[str],
    ) -> list[dict[str, Any]]:
        updated_profiles = [dict(profile) for profile in profiles]
        for profile in updated_profiles:
            agent_id = str(profile.get("agent_id") or "")
            if agent_id in participating_ids:
                capital_ceiling = float(profile.get("capital_ceiling") or 250000)
                profile["current_capital"] = (
                    min(
                        capital_ceiling,
                        float(profile.get("current_capital") or 100000) + _DISCUSSION_AWARD,
                    )
                )
        return updated_profiles

    def run_discussion(self, trade_date: str | None = None) -> dict[str, Any]:
        today_str = trade_date or date.today().isoformat()
        profiles = self._load_registry()
        active_agents = [
            profile for profile in profiles if profile.get("status") in _ACTIVE_STATUSES
        ]
        if not active_agents:
            return {"status": "no_active_agents", "date": today_str}

        agent_entries: dict[str, list[dict[str, Any]]] = {}
        for profile in active_agents:
            agent_id = str(profile.get("agent_id") or "")
            if not agent_id:
                continue
            entries = self._load_notebook_entries(agent_id, days=7)
            if entries:
                agent_entries[agent_id] = entries

        participating_ids = list(agent_entries.keys())
        if not participating_ids:
            return {"status": "no_entries", "date": today_str}

        notebook_text = json.dumps(agent_entries, ensure_ascii=False, indent=2)
        discussion_default = {
            "consensus": [],
            "disputes": [],
            "suggestions_by_agent": {},
            "graduation_candidates": [],
        }

        system_prompt = (
            "你是一个 A 股多策略 Agent 联赛的复盘主持人。"
            "根据各 Agent 的近期观察日志，生成一份结构化讨论结果。"
            "输出纯 JSON，不加任何解释文字。"
        )
        user_prompt = (
            f"以下是各 Agent 近 7 日的观察日志（JSON）：\n\n{notebook_text}\n\n"
            "请输出 JSON，格式为：\n"
            '{"consensus": ["共识点..."], "disputes": ["争议点..."], '
            '"suggestions_by_agent": {"agent_id": ["建议..."]}, '
            '"graduation_candidates": ["agent_id..."]}'
        )

        try:
            discussion_payload = self._parse_json_or_default(
                self._call_llm(system_prompt, user_prompt),
                discussion_default,
            )
        except Exception as exc:
            return {
                "status": "llm_unavailable",
                "date": today_str,
                "participating_agents": participating_ids,
                "error": str(exc),
            }

        suggestions_text = json.dumps(
            discussion_payload.get("suggestions_by_agent", {}),
            ensure_ascii=False,
            indent=2,
        )
        system_prompt2 = (
            "你是一个 A 股多策略 Agent，需要对讨论建议做出回应。"
            "输出纯 JSON，不加任何解释文字。"
        )
        user_prompt2 = (
            f"讨论主持人给各 Agent 的建议如下：\n\n{suggestions_text}\n\n"
            f"参与讨论的 Agent ID 列表：{participating_ids}\n"
            "请为每个 Agent 输出回应，格式：\n"
            '{"agent_id": {"absorbed": ["吸收的洞察..."], "rejected": ["拒绝的..."], "will_try": "..."}}'
        )

        try:
            agent_responses = self._parse_json_or_default(
                self._call_llm(system_prompt2, user_prompt2),
                {},
            )
        except Exception as exc:
            return {
                "status": "llm_unavailable",
                "date": today_str,
                "participating_agents": participating_ids,
                "error": str(exc),
            }

        suggestions_by_agent = discussion_payload.get("suggestions_by_agent") or {}
        for agent_id in participating_ids:
            response = agent_responses.get(agent_id, {})
            if not isinstance(response, dict):
                response = {}
            self._append_absorbed_insights(agent_id, list(response.get("absorbed") or []))
            suggestions = suggestions_by_agent.get(agent_id) or []
            if not isinstance(suggestions, list):
                suggestions = [suggestions]
            self._append_discussion_memory(
                agent_id,
                discussion_date=today_str,
                response=response,
                suggestions=suggestions,
            )

        discussion_record = {
            "date": today_str,
            "participating_agents": participating_ids,
            "discussion": discussion_payload,
            "agent_responses": agent_responses,
        }
        self._write_json(
            self.runtime_root / "shared_notebook" / "discussions" / f"{today_str}.json",
            discussion_record,
        )

        self._append_discussion_awards(participating_ids, today_str)
        self._save_registry(
            self._apply_discussion_award(profiles, set(participating_ids))
        )
        notification = self._notify_discussion(discussion_record)

        return {
            "status": "ok",
            "date": today_str,
            "participating_agents": participating_ids,
            "consensus_count": len(discussion_payload.get("consensus") or []),
            "graduation_candidates": discussion_payload.get("graduation_candidates") or [],
            "notification": notification,
        }

    def _notify_discussion(self, discussion_record: dict[str, Any]) -> dict[str, Any]:
        try:
            from wyckoff_quant.interfaces.openclaw_group_notifier import OpenClawGroupNotifier

            notifier = OpenClawGroupNotifier.from_runtime_root(self._selection_runtime_root())
            if notifier is None:
                return {"status": "skipped", "reason": "openclaw_group_notifier_not_configured"}
            discussion = dict(discussion_record.get("discussion") or {})
            consensus = [str(item) for item in discussion.get("consensus") or []]
            disputes = [str(item) for item in discussion.get("disputes") or []]
            participants = [str(item) for item in discussion_record.get("participating_agents") or []]
            lines = [
                f"参与主策: {', '.join(participants)}",
                f"共识数: {len(consensus)} | 争议数: {len(disputes)}",
            ]
            for item in consensus[:3]:
                lines.append(f"共识: {item}")
            for item in disputes[:2]:
                lines.append(f"争议: {item}")
            return notifier.notify_custom_message(
                agent_id="league",
                trade_date=str(discussion_record.get("date") or ""),
                phase="discussion",
                title="主策讨论会",
                lines=lines,
                payload=discussion_record,
            )
        except Exception as exc:
            return {"status": "error", "error": str(exc)}
