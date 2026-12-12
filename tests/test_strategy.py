from pathlib import Path

import pytest

from gtm_graph.store import Store
from gtm_graph.strategy import StrategyError, load_strategy, sync_strategy

MINIMAL = """
[seller]
name = "S"
description = "d"

[[objectives]]
id = "o1"
name = "O"
metric = "m"

[[icps]]
id = "i1"
name = "I"
employees_min = 10

[[plays]]
id = "p1"
name = "P"
objective = "o1"
icps = ["i1"]
trigger = { kind = "funding", within_days = 30 }
action = "a"
"""


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "strategy.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_repo_strategy_loads(strategy_path: Path) -> None:
    s = load_strategy(strategy_path)
    assert s.seller == "Lumenfold"
    assert {p.id for p in s.plays} == {
        "new_data_leader",
        "hiring_surge",
        "post_funding",
        "data_incident",
    }
    hiring = next(p for p in s.plays if p.id == "hiring_surge")
    assert hiring.trigger.min_count == 3


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('objective = "o1"', 'objective = "nope"', "unknown objective"),
        ('icps = ["i1"]', 'icps = ["i9"]', "unknown icps"),
        ('kind = "funding"', 'kind = "rumor"', "unknown signal kind"),
        ("within_days = 30", "within_days = 0", "must be > 0"),
    ],
)
def test_broken_references_are_rejected(
    tmp_path: Path, old: str, new: str, message: str
) -> None:
    with pytest.raises(StrategyError, match=message):
        load_strategy(write(tmp_path, MINIMAL.replace(old, new)))


def test_duplicate_ids_are_rejected(tmp_path: Path) -> None:
    dup = MINIMAL + '\n[[icps]]\nid = "i1"\nname = "again"\n'
    with pytest.raises(StrategyError, match="duplicate icp ids"):
        load_strategy(write(tmp_path, dup))


def test_cli_reports_broken_strategy_without_traceback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import gtm_graph.__main__ as cli

    write(tmp_path, MINIMAL.replace('icps = ["i1"]', 'icps = ["i9"]'))
    monkeypatch.setattr(cli, "REPO_ROOT", tmp_path)
    db = tmp_path / "graph.db"

    assert cli.main(["--db", str(db), "strategy"]) == 1
    err = capsys.readouterr().err
    assert err == "error: play p1: unknown icps ['i9']\n"
    s = Store(db)
    assert s.nodes_of_type("play") == []
    s.close()


def test_sync_writes_strategy_layer(store: Store, strategy_path: Path) -> None:
    sync_strategy(store, load_strategy(strategy_path), "strategy.toml")
    assert len(store.nodes_of_type("play")) == 4
    serves = store.facts_for("play:data_incident", "serves_objective")
    assert [f.object_id for f in serves] == ["objective:faster_cycles"]
    icps = store.facts_for("play:new_data_leader", "applies_to_icp")
    assert {f.object_id for f in icps} == {
        "icp:modern_stack_midmarket",
        "icp:regulated_enterprise",
    }
    assert serves[0].provenance.source_kind == "strategy"


def test_resync_replaces_instead_of_duplicating(
    store: Store, strategy_path: Path
) -> None:
    s = load_strategy(strategy_path)
    sync_strategy(store, s, "strategy.toml")
    sync_strategy(store, s, "strategy.toml")
    assert len(store.facts_by_kind("strategy")) == 4 + 6
