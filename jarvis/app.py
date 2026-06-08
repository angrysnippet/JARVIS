"""Jarvis orchestrator — wires the layers together for a single turn or chat.

Flow per turn (Phase 1):
  input -> ModeRouter -> PromptBuilder (Context Assembler)
        -> CloudBrain (tool-use loop) -> output, transcript persisted.
"""
from __future__ import annotations

import sys
from typing import Callable

from .brain.cloud_llm import CloudBrain
from .brain.local_llm import LocalBrain
from .brain.prompt_builder import PromptBuilder
from .config import Config
from .core.mode_router import Mode, ModeRouter
from .core.state import State
from .core.decision import DecisionAuditor
from .memory.consolidator import Consolidator
from .memory.store import MemoryStore
from .memory.writer import MemoryWriter
from .playbooks.executor import PlaybookExecutor
from .playbooks.loader import load_playbooks
from .playbooks.matcher import PlaybookMatcher
from .playbooks.models import Playbook
from .tools.audit import AuditLog
from .tools.filesystem import FileSystemTool
from .tools.registry import ToolRegistry
from .tools.web import WebTool


def _default_confirm(tool_name: str, args: dict) -> bool:
    sys.stdout.write(f"\n[confirm] {tool_name}({args}) - proceed? [y/N] ")
    sys.stdout.flush()
    try:
        return input().strip().lower() in ("y", "yes")
    except EOFError:
        return False


class Jarvis:
    def __init__(self, config: Config, confirm_fn: Callable[[str, dict], bool] | None = None):
        self.config = config
        self.state = State(config.state_path)
        self.mode_router = ModeRouter(self.state, config.default_mode)
        self.memory = MemoryStore(config.db_path, config=config)
        self.prompt_builder = PromptBuilder(config, self.memory)
        self.audit = AuditLog(config.audit_log_path, self.state.session_id)
        self.confirm_fn = confirm_fn or _default_confirm
        self._messages: list[dict] = []  # running transcript for chat sessions
        self._playbooks: dict[str, Playbook] | None = None
        self._matcher: PlaybookMatcher | None = None
        self._router = None              # kernel planner, lazily built
        self._memory_service = None      # unified memory front door, lazily built

    # --- brain construction ---
    def _cloud_brain(self) -> CloudBrain:
        if not self.config.anthropic_api_key:
            raise RuntimeError(
                "ANTHROPIC_API_KEY is not set. Set it in your environment first."
            )
        cloud = self.config.get("brain", "cloud", default={})
        return CloudBrain(
            api_key=self.config.anthropic_api_key,
            model=self.config.cloud_model,
            max_tokens=cloud.get("max_tokens", 4096),
            temperature=cloud.get("temperature", 0.3),
        )

    def _local_brain(self) -> LocalBrain:
        local = self.config.get("brain", "local", default={})
        return LocalBrain(
            endpoint=local.get("endpoint", "http://localhost:11434/api/chat"),
            model=local.get("model", "qwen3:8b"),
            timeout=local.get("timeout", 300),
            think=local.get("think", False),       # off = skip qwen3's <think>, much faster
            keep_alive=local.get("keep_alive", "30m"),
        )

    @staticmethod
    def _flatten_system(system_blocks: list[dict]) -> str:
        return "\n\n".join(b.get("text", "") for b in system_blocks).strip()

    def cloud_available(self) -> bool:
        """Frontier brain is opt-in: available only when an API key is set."""
        return bool(self.config.anthropic_api_key)

    def _cloud_for(self, task: str) -> bool:
        """Should this task use the frontier brain? True only when a key is set
        AND the task is in brain.cloud_for. Default: audit/team/week (the
        high-reasoning tasks). Add 'chat' to also route the main app turns there."""
        tasks = self.config.get("brain", "cloud_for",
                                default=["audit", "team", "week"])
        return self.cloud_available() and task in tasks

    def _run_brain(self, system_blocks, messages, registry, on_text, on_tool,
                   prefer_cloud: bool = False):
        """Pick local vs cloud and run. Prefers local (free) when reachable;
        falls back to cloud; gives a clear message if neither is available.

        prefer_cloud routes a high-reasoning turn to the frontier model *when a
        key is set* (Decision #3) -- otherwise it stays local. If the cloud call
        fails (no credits, network), it falls back to the local brain."""
        # Cap chat reply length so spoken replies stay snappy (voice surfaces) and
        # generation doesn't run long. Chat-only: team/playbooks/memory paths
        # don't pass this, so their outputs stay full-length. None = uncapped.
        chat_cap = self.config.get("brain", "chat_max_tokens", default=None)
        if prefer_cloud and self.cloud_available():
            try:
                return self._cloud_brain().run(
                    system_blocks=system_blocks, messages=messages,
                    registry=registry, on_text=on_text, on_tool=on_tool)
            except Exception as e:
                local = self._local_brain()
                if local.available() and local.has_model():
                    return local.run(self._flatten_system(system_blocks), messages,
                                     registry=registry, on_text=on_text,
                                     on_tool=on_tool, num_predict=chat_cap)
                raise RuntimeError(f"Cloud brain failed and no local fallback: {e}")
        prefer_local = self.config.get("brain", "prefer_local", default=False)
        local = self._local_brain()
        if prefer_local and local.available():
            if not local.has_model():
                raise RuntimeError(
                    f"Ollama is running but the model '{local.model}' isn't pulled. "
                    f"Run:  ollama pull {local.model}")
            return local.run(self._flatten_system(system_blocks), messages,
                             registry=registry, on_text=on_text, on_tool=on_tool,
                             num_predict=chat_cap)
        if self.config.anthropic_api_key:
            return self._cloud_brain().run(
                system_blocks=system_blocks, messages=messages,
                registry=registry, on_text=on_text, on_tool=on_tool)
        if prefer_local:
            raise RuntimeError(
                "Local brain selected but Ollama isn't reachable. Start Ollama "
                "(or set ANTHROPIC_API_KEY to use the cloud). See `jarvis doctor`.")
        raise RuntimeError(
            "No brain available: set ANTHROPIC_API_KEY or run Ollama "
            "(brain.prefer_local).")

    def _agent_run(self, system_text, messages, registry, on_text=None, on_tool=None,
                   prefer_cloud: bool = False):
        """A tool-capable agentic turn that takes a plain-string system prompt and
        runs on whichever brain is active (local-first). Used by the agent team so
        it stays brain-agnostic. Mirrors `_run_brain`'s selection + error messages."""
        if prefer_cloud and self.cloud_available():
            try:
                return self._cloud_brain().run(
                    system_blocks=[{"type": "text", "text": system_text}],
                    messages=messages, registry=registry,
                    on_text=on_text, on_tool=on_tool)
            except Exception:
                local = self._local_brain()
                if local.available() and local.has_model():
                    return local.run(system_text, messages, registry=registry,
                                     on_text=on_text, on_tool=on_tool)
                raise
        prefer_local = self.config.get("brain", "prefer_local", default=False)
        local = self._local_brain()
        if prefer_local and local.available():
            if not local.has_model():
                raise RuntimeError(
                    f"Ollama is running but the model '{local.model}' isn't pulled. "
                    f"Run:  ollama pull {local.model}")
            return local.run(system_text, messages, registry=registry,
                             on_text=on_text, on_tool=on_tool)
        if self.config.anthropic_api_key:
            return self._cloud_brain().run(
                system_blocks=[{"type": "text", "text": system_text}],
                messages=messages, registry=registry,
                on_text=on_text, on_tool=on_tool)
        if prefer_local:
            raise RuntimeError(
                "Local brain selected but Ollama isn't reachable. Start Ollama "
                "(or set ANTHROPIC_API_KEY to use the cloud). See `jarvis doctor`.")
        raise RuntimeError(
            "No brain available: set ANTHROPIC_API_KEY or run Ollama "
            "(brain.prefer_local).")

    def run_team(self, task: str, *,
                 on_event: Callable[[str, str], None] | None = None) -> "TeamResult":
        """Run the multi-agent team (lead plans -> teammates execute -> lead
        synthesizes) on the free local brain. Returns a TeamResult."""
        from .agents import AgentTeam
        registry = self._registry(Mode.PERSONAL)
        registry.confirm_fn = lambda name, args: True  # team writes to workspace
        pc = self._cloud_for("team")   # frontier brain for the team when key is set
        team = AgentTeam(
            run_fn=lambda system, messages, reg, on_text=None, on_tool=None:
                self._agent_run(system, messages, reg, on_text=on_text,
                                on_tool=on_tool, prefer_cloud=pc),
            complete_fn=self._completion_fn(prefer_cloud=pc),
            registry=registry,
            llm_system=self._llm_system(),
            on_event=on_event,
        )
        result = team.run(task)

        # Save the final answer to the workspace so there's a durable artifact.
        try:
            from .tools.filesystem import FileSystemTool
            import re
            import time
            slug = re.sub(r"[^a-z0-9]+", "_", task.lower()).strip("_")[:40] or "task"
            rel = f"outputs/team_{slug}_{time.strftime('%Y%m%d_%H%M%S')}.md"
            body = (f"# Team answer: {task}\n\n{result.final}\n\n"
                    f"---\n\n## How the team worked\n\n"
                    + "\n\n".join(f"### {s.title} ({s.agent})\n_Task: {s.task}_\n\n"
                                  f"{s.output}" for s in result.steps))
            FileSystemTool(self.config.workspace_dir).write_file(rel, body)
            result.saved_path = rel
            if on_event:
                on_event("saved", rel)
        except Exception as e:  # saving is best-effort; never fail the run over it
            if on_event:
                on_event("warn", f"could not save transcript: {e}")
        return result

    def _registry(self, mode: Mode) -> ToolRegistry:
        fs = FileSystemTool(self.config.workspace_dir)
        wf = self.config.get("tools", "web_fetch", default={})
        web = WebTool(
            tavily_api_key=self.config.tavily_api_key,
            timeout=wf.get("timeout_seconds", 20),
            max_chars=wf.get("max_chars", 12000),
        )
        return ToolRegistry(fs, web, self.audit, self.confirm_fn, mode=mode.value,
                            vision_fn=self.see_screen)

    # --- playbooks (Phase 4) ---
    def playbooks(self) -> dict[str, Playbook]:
        if self._playbooks is None:
            self._playbooks = load_playbooks(self.config.playbooks_dir)
        return self._playbooks

    def matcher(self) -> PlaybookMatcher:
        if self._matcher is None:
            # Embedding fallback embeds the query every turn (slow on a small GPU).
            # Default off: explicit regex triggers still fire instantly. Turn on with
            # playbooks.embedding_fallback for fuzzy phrasing at a latency cost.
            embedder = (self.memory.embedder
                        if self.config.get("playbooks", "embedding_fallback",
                                            default=False) else None)
            self._matcher = PlaybookMatcher(self.playbooks(), embedder)
        return self._matcher

    def _llm_system(self) -> str:
        parts = []
        for p in (self.config.personal_system_path, self.config.profile_path):
            if p.exists():
                parts.append(p.read_text(encoding="utf-8").strip())
        return "\n\n".join(parts)

    def run_playbook(self, pb: Playbook | str, inputs: dict, *,
                     on_progress: Callable[[str], None] | None = None,
                     ask_user: Callable[[str], str] | None = None):
        if isinstance(pb, str):
            pb = self.playbooks().get(pb)
            if pb is None:
                raise RuntimeError(f"no playbook named {pb!r}")
        # Workflow writes land in the workspace; auto-approve within it.
        registry = self._registry(Mode.PERSONAL)
        registry.confirm_fn = lambda name, args: True
        executor = PlaybookExecutor(
            brain_complete=self._completion_fn(),  # local-first, cloud fallback
            registry=registry,
            memory_recall=lambda tag: [f["content"]
                                       for f in self.memory.recall(tag, top_k=3)],
            on_progress=on_progress,
            ask_user=ask_user,
            llm_system=self._llm_system(),
        )
        result = executor.execute(pb, inputs)
        self.memory.log_playbook_run(
            pb.name, self.state.session_id, result.success, inputs,
            result.duration_seconds, result.error)
        return result

    # --- public API ---
    def router(self) -> "Router":
        if self._router is None:
            from .kernel.router import Router
            self._router = Router(self)
        return self._router

    def ask(self, text: str, *, on_text: Callable[[str], None] | None = None,
            on_tool: Callable[[str, dict], None] | None = None,
            on_progress: Callable[[str], None] | None = None,
            keep_history: bool = False) -> tuple[str, Mode]:
        """Route one request through the kernel planner and return (reply, mode).

        The classify->dispatch logic lives in `kernel/router.py`; this stays the
        stable public entry point that every surface/the kernel calls."""
        return self.router().handle(
            text, on_text=on_text, on_tool=on_tool,
            on_progress=on_progress, keep_history=keep_history)

    def remember(self, content: str, category: str = "fact") -> dict:
        return self.memory.remember(content, category=category, source="user_taught")

    def recall(self, query: str, top_k: int = 8) -> list[dict]:
        return self.memory.recall(query, top_k=top_k)

    # --- Perception: let Jarvis see the screen (only when invoked) ---
    def see_screen(self, question: str | None = None, bbox: tuple | None = None,
                   on_text: Callable[[str], None] | None = None) -> str:
        from .core.screen import capture_png, screen_capture_available
        from .brain.vision_llm import LocalVision
        if not screen_capture_available():
            return "ERROR: screen capture unavailable (Pillow/ImageGrab missing)."
        local = self.config.get("brain", "local", default={})
        vis = LocalVision(
            endpoint=local.get("endpoint", "http://localhost:11434/api/chat"),
            model=self.config.get("brain", "vision", "model", default="qwen2.5vl:3b"),
        )
        if not vis.has_model():
            return (f"ERROR: vision model '{vis.model}' not found. Pull it: "
                    f"`ollama pull {vis.model}`.")
        try:
            png = capture_png(bbox=bbox)
        except RuntimeError as e:
            return f"ERROR: {e}"
        prompt = question or (
            "This is a screenshot of Aditya's screen. In 2-4 short sentences say what's "
            "on it and flag anything he likely needs help with (errors, problems, next "
            "steps). Be concise.")
        return vis.see(prompt, png, on_text=on_text)

    # --- Minimum Jarvis Loop: daily container for the 30-day experiment ---
    def journal(self):
        from .core.journal import Journal
        return Journal(self.config.data_dir / "journal.jsonl")

    def week_review(self) -> str:
        """Weekly fragmentation review over the journal + the decisions log."""
        decisions = ""
        try:
            p = self.config.data_dir / "decisions.md"
            if p.exists():
                decisions = p.read_text(encoding="utf-8")[-2000:]
        except Exception:
            pass
        return self.journal().review(
            self._completion_fn(prefer_cloud=self._cloud_for("week")),
            decisions=decisions)

    # --- Decision Auditor: attack fragmentation at the moment of choice ---
    def audit_decision(self, proposal: str) -> str:
        """Audit a proposed commitment against Aditya's goals, hours, and
        fragmentation risk. Logs to data/decisions.md. Returns the rendered audit."""
        auditor = DecisionAuditor(
            self._completion_fn(prefer_cloud=self._cloud_for("audit")),
            log_path=self.config.data_dir / "decisions.md")
        focus = ""
        try:
            p = self.config.self_observations_path
            if p.exists():
                focus = p.read_text(encoding="utf-8")[:800]
        except Exception:
            pass
        return auditor.audit(proposal, current_focus=focus).render()

    # --- unified memory service (single front door over the 4 stores) ---
    def memory_service(self):
        if self._memory_service is None:
            from .memory.service import MemoryService
            self._memory_service = MemoryService(
                self.config, self.memory, self._completion_fn)
        return self._memory_service

    def reconcile(self, deep: bool = False) -> dict:
        """Reconcile the memory stores (consolidate + cross-store conflict check).
        Replaces the manual consolidate/conflicts dance."""
        return self.memory_service().reconcile(deep=deep)

    # --- living self-model: Jarvis deepening its understanding of Aditya ---
    def self_model(self):
        # one owner of the SelfModel, via the memory service
        return self.memory_service().self_model()

    # --- curiosity: open questions Jarvis wants to ask to know Aditya better ---
    def curiosity(self):
        from .core.curiosity import Curiosity
        return Curiosity(self.config.data_dir / "curiosity.md", self._completion_fn())

    def grow_curiosity(self) -> list[str]:
        """Generate new open questions from the current conversation. Best-effort."""
        try:
            exchanges = self._exchanges_from_messages(self._messages)
            if not exchanges:
                return []
            known = self.self_model().render()
            p = self.config.profile_path
            if p.exists():
                known += "\n" + p.read_text(encoding="utf-8")
            return self.curiosity().generate(exchanges, known)
        except Exception:
            return []

    def reflect(self, exchanges: list[tuple[str, str]]) -> list[str]:
        """Deepen the living self-model from conversation exchanges (user, assistant).
        Returns the newly learned observations. Best-effort; never raises."""
        return self.self_model().reflect(exchanges)

    def reflect_session(self, messages: list[dict] | None = None) -> list[str]:
        """Reflect on the current session (or a given transcript) to deepen the
        self-model. Defaults to this session's messages, falls back to the last
        logged conversation. Returns newly learned observations."""
        if messages is None:
            messages = self._messages or (
                (self.memory.last_transcript() or (None, []))[1])
        return self.reflect(self._exchanges_from_messages(messages))

    @staticmethod
    def _exchanges_from_messages(messages: list[dict]) -> list[tuple[str, str]]:
        def _txt(c):
            if isinstance(c, str):
                return c
            if isinstance(c, list):
                return " ".join(b.get("text", "") for b in c
                                if isinstance(b, dict) and b.get("type") == "text")
            return ""
        exchanges, pending = [], None
        for m in messages or []:
            role, text = m.get("role"), _txt(m.get("content"))
            if role == "user":
                pending = text
            elif role == "assistant" and pending is not None and text:
                exchanges.append((pending, text))
                pending = None
        return exchanges

    # --- memory writer / consolidation ---
    def _completion_fn(self, prefer_cloud: bool = False) -> Callable[[str, str], str]:
        """A non-streaming LLM call (fact extraction, audits, briefings...).
        prefer_cloud routes high-reasoning calls to the frontier model when a key
        is set (Decision #3); otherwise local-first. Cloud failures (no credits,
        network) fall back to the local brain."""
        local = self._local_brain()
        if prefer_cloud and self.cloud_available():
            cloud = self._cloud_brain()

            def complete(system: str, user: str) -> str:
                try:
                    return cloud.complete(system, user)
                except Exception:
                    if local.available():
                        return local.complete(system, user)
                    raise
            return complete
        if local.available():
            return local.complete
        return self._cloud_brain().complete

    def extract_memories(self, messages: list[dict] | None = None) -> dict:
        """Run the Memory Writer over a transcript (defaults to the last
        logged session)."""
        if messages is None:
            last = self.memory.last_transcript()
            messages = last[1] if last else []
        writer = MemoryWriter(self.memory, self._completion_fn())
        return writer.extract_and_store(messages)

    def consolidate(self) -> dict:
        return Consolidator(self.memory).run()

    def pending_conflicts(self) -> list[dict]:
        return self.memory.pending_conflicts()

    def persist_conversation(self) -> None:
        """Flush the running transcript to the store NOW, keyed by session_id.
        Safe to call after every turn — `log_conversation` upserts — so a crash
        or a hard kill never loses the conversation. Best-effort."""
        if not self._messages:
            return
        mode = self.state.current_mode or "personal"
        try:
            self.memory.log_conversation(self.state.session_id, mode, self._messages)
        except Exception:
            pass
        try:    # encrypted at-rest copy of the conversation
            self.encrypted_log().save(self.state.session_id, mode, self._messages)
        except Exception:
            pass

    def encrypted_log(self):
        """Lazy encrypted conversation archive (data/conversations_enc/*.enc)."""
        if getattr(self, "_enc_log", None) is None:
            from .core.seclog import EncryptedConversationLog
            self._enc_log = EncryptedConversationLog(self.config.data_dir)
        return self._enc_log

    def summarize_session(self, messages: list[dict] | None = None) -> str:
        """One- or two-sentence recap of a conversation, for the History list and
        for long-term recall. Best-effort; returns '' if it can't summarize."""
        messages = messages if messages is not None else self._messages
        exchanges = self._exchanges_from_messages(messages)
        if not exchanges:
            return ""
        convo = "\n".join(f"User: {u}\nJarvis: {a}" for u, a in exchanges)[:4000]
        system = ("Summarize this conversation in ONE or TWO sentences, in the "
                  "third person, capturing what the user wanted and any decision "
                  "or outcome. Be specific (names, topics). No preamble.")
        try:
            return self._completion_fn()(system, convo).strip()
        except Exception:
            return ""

    def end_session(self, extract: bool = False) -> dict | None:
        result = None
        if self._messages:
            # Generate a recap, store it on the conversation row AND as a
            # recallable 'history' fact so future turns can surface "last time
            # you…" suggestions through the normal recall path.
            summary = self.summarize_session(self._messages)
            self.memory.log_conversation(
                self.state.session_id, self.state.current_mode or "personal",
                self._messages, summary=summary)
            if summary:
                try:
                    self.memory.remember(summary, category="history",
                                         source="conversation")
                except Exception:
                    pass
            if extract:
                result = self.extract_memories(self._messages)
        self._auto_reconcile()
        self.memory.close()
        return result

    def _auto_reconcile(self) -> None:
        """The 'nightly job', automated: reconcile the stores at most once a day
        on shutdown so the user never has to run `consolidate`. Best-effort."""
        try:
            from datetime import date
            today = date.today().isoformat()
            if self.state.get("last_reconcile") == today:
                return
            self.memory_service().reconcile(deep=False)
            self.state.set("last_reconcile", today)
        except Exception:
            pass
