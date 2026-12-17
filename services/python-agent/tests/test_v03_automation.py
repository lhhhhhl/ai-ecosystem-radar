from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from radar_agent.automation.digest_runner import load_watch_config, run_scheduled_digest
from radar_agent.gateway.service import RadarGatewayEngine
from radar_agent.gateway.store import LocalSQLiteStore
from radar_agent.mcp.cli import main as audit_cli_main


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def test_watch_config_and_zero_server_digest_outputs(tmp_path: Path, monkeypatch) -> None:
    # Ensure no accidental webhook/SMTP secrets leak into offline test
    for var in ("FEISHU_WEBHOOK_URL", "GENERIC_WEBHOOK_URL", "SMTP_HOST", "LLM_API_KEY"):
        monkeypatch.delenv(var, raising=False)

    cfg_path = _repo_root() / "configs" / "radar_watch.yaml"
    cfg = load_watch_config(cfg_path)
    assert "profile" in cfg and "digest" in cfg
    assert "DeepSeek" in cfg["profile"]["vendors"]

    out_dir = tmp_path / "digest_out"
    summary_file = tmp_path / "step_summary.md"
    result = run_scheduled_digest(
        db_path=tmp_path / "actions.db",
        config_path=cfg_path,
        out_dir=out_dir,
        offline=True,
        send_notifications=True,
        step_summary_path=summary_file,
    )

    assert result["total_events"] >= 4
    assert result["deprecation_count"] >= 1
    assert result["delivery"] == {"skipped": True, "reason": "No webhook or SMTP secret configured"}

    md_path = out_dir / "daily-briefing.md"
    html_path = out_dir / "index.html"
    json_path = out_dir / "summary.json"
    assert md_path.exists() and html_path.exists() and json_path.exists()

    md_text = md_path.read_text(encoding="utf-8")
    assert "DeepSeek" in md_text
    assert summary_file.read_text(encoding="utf-8").strip() == md_text.strip()

    html_text = html_path.read_text(encoding="utf-8")
    assert "<!doctype html>" in html_text.lower()
    assert "<script" not in html_text.lower()  # Zero external/inline script dependency
    assert "DeepSeek" in html_text
    assert "gpt-4-turbo" in html_text

    parsed_summary = json.loads(json_path.read_text(encoding="utf-8"))
    assert parsed_summary["total_events"] == result["total_events"]


def test_live_digest_filters_before_limit_and_reports_real_counts(tmp_path, monkeypatch):
    original = LocalSQLiteStore.list_sources

    def sources(store):
        first, second, third, *_ = original(store)
        return [dict(first, enabled=False), dict(second, enabled=True), dict(third, enabled=True)]

    def collect(engine, mode, source_ids):
        assert mode == "live" and source_ids == [original(engine.store)[1]["id"]]
        assert not engine.store.list_events()  # never seed demo signals on a live run
        return dict(mode=mode, sources_checked=1, failures=0, new_events_created=2)

    monkeypatch.setattr(LocalSQLiteStore, "list_sources", sources)
    monkeypatch.setattr(RadarGatewayEngine, "run_collection", collect)
    run_scheduled_digest(db_path=tmp_path / "live.db", out_dir=tmp_path, max_sources=1,
                         step_summary_path=tmp_path / "summary.md")
    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert "检查 <code>1</code>" in html and "新增信号 <code>2</code>" in html
    assert "成功 1 个" in (tmp_path / "summary.md").read_text(encoding="utf-8")


def test_live_digest_cannot_silently_succeed_without_sources(tmp_path, monkeypatch):
    def failed(engine, mode, source_ids):
        return dict(mode=mode, sources_checked=len(source_ids), failures=len(source_ids), new_events_created=0)

    monkeypatch.setattr(RadarGatewayEngine, "run_collection", failed)
    with pytest.raises(RuntimeError, match="No sources collected"):
        run_scheduled_digest(db_path=tmp_path / "live.db", out_dir=tmp_path)
    monkeypatch.setattr(LocalSQLiteStore, "list_sources", lambda store: [])
    with pytest.raises(RuntimeError, match="No enabled sources"):
        run_scheduled_digest(db_path=tmp_path / "empty.db", out_dir=tmp_path)


def test_audit_cli_github_actions_outputs_and_markdown_export(tmp_path: Path, monkeypatch, capsys) -> None:
    sample = tmp_path / "user_repo"
    sample.mkdir()
    (sample / "app.py").write_text('MODEL = "gpt-4-turbo"\n', encoding="utf-8")

    md_out = tmp_path / "report.md"
    json_out = tmp_path / "report.json"
    gh_out = tmp_path / "gh_output.txt"
    gh_summary = tmp_path / "gh_summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(gh_summary))

    rc = audit_cli_main(
        [
            str(sample),
            "--db",
            str(tmp_path / "audit.db"),
            "--markdown-out",
            str(md_out),
            "--json-out",
            str(json_out),
            "--write-step-summary",
            "--github-output",
            str(gh_out),
            "--fail-on-critical",
        ]
    )
    capsys.readouterr()
    assert rc == 2
    assert "gpt-4-turbo" in md_out.read_text(encoding="utf-8")
    assert json.loads(json_out.read_text(encoding="utf-8"))["overall_risk"] == "CRITICAL"
    assert "gpt-4-turbo" in gh_summary.read_text(encoding="utf-8")

    kv = dict(line.split("=", 1) for line in gh_out.read_text(encoding="utf-8").splitlines() if "=" in line)
    assert kv["overall_risk"] == "CRITICAL"
    assert int(kv["prod_critical_count"]) >= 1
    assert kv["report_path"] == str(md_out)


def test_github_action_and_scheduled_workflow_yaml_valid() -> None:
    root = _repo_root()
    action_doc = yaml.safe_load((root / "action.yml").read_text(encoding="utf-8"))
    assert action_doc["runs"]["using"] == "composite"
    for key in ("repo-path", "fail-on-critical", "create-issue", "write-summary"):
        assert key in action_doc["inputs"]
    for key in ("overall-risk", "critical-count", "prod-critical-count", "max-monthly-savings-usd"):
        assert key in action_doc["outputs"]

    wf_doc = yaml.safe_load((root / ".github" / "workflows" / "scheduled-digest.yml").read_text(encoding="utf-8"))
    assert "daily-digest" in wf_doc["jobs"]
    on_block = wf_doc.get("on") or wf_doc.get(True)  # PyYAML parses bare `on:` as boolean True
    assert "schedule" in on_block and "workflow_dispatch" in on_block
