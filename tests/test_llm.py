"""Provider fallback: the owner is warned once when the main AI is down and once when it is back."""
from agent import llm as L


class Fake:
    def __init__(self, name, broken=False):
        self.name, self.broken, self.calls = name, broken, 0

    def generate(self, *args):
        self.calls += 1
        if self.broken:
            raise RuntimeError("[WinError 2] The system cannot find the file specified")
        return f"from {self.name}"


def test_fallback_warns_once_and_recovers(monkeypatch):
    claude, gemini = Fake("Claude", broken=True), Fake("Gemini")
    ai = L.LLM([claude, gemini])
    clock = [1000.0]
    monkeypatch.setattr(L.time, "time", lambda: clock[0])

    assert ai._generate("s", "p", None) == "from Gemini"
    assert ai._generate("s", "p", None) == "from Gemini"
    assert claude.calls == 1  # while down, Claude is not tried on every request
    assert len(ai.notices) == 1 and ai.notices[0].startswith("⚠️ Claude")

    claude.broken = False
    clock[0] += L.RETRY_MINUTES * 60 + 1
    assert ai._generate("s", "p", None) == "from Claude"
    assert ai.notices[-1] == "✅ Claude знову працює."
    assert len(ai.notices) == 2


def test_claude_path_is_found_again_after_an_update(monkeypatch, tmp_path):
    new_exe = tmp_path / "claude.exe"
    new_exe.write_text("")
    monkeypatch.setattr(L, "find_claude_cli", lambda configured="": str(new_exe))
    monkeypatch.setattr(L.subprocess, "run", lambda *a, **k: type("P", (), {"stdout": '{"result": "ok"}', "stderr": ""})())
    claude = L.ClaudeCLI(str(tmp_path / "old" / "claude.exe"), "opus", "sonnet")
    assert claude.generate("s", "p", None, 0.4, True) == "ok"
    assert claude.exe == str(new_exe)
