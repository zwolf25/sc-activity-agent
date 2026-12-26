from pathlib import Path

T = Path(__file__).resolve().parent.parent / "sc_activity_agent" / "web" / "templates"


def test_every_table_has_a_caption():
    for f in T.glob("*.html"):
        s = f.read_text()
        assert s.count("<table") == s.count("<caption"), f.name


def test_skip_link_targets_main():
    s = (T / "base.html").read_text()
    assert 'href="#main"' in s and '<main id="main"' in s
