from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_agents_file_matches_claude_file():
    claude, agents = (
        (ROOT / name).read_text(encoding='utf-8')
        for name in ('CLAUDE.md', 'AGENTS.md')
    )
    assert claude == agents, 'Copy CLAUDE.md over AGENTS.md'
