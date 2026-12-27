"""Player saves must remain untouched until the mode-specific entrance is confirmed."""

from unittest.mock import Mock

import pytest

from mfa.graphs import EDGES
from mfa.modes import THEMES, roguelike, stronghold_protocol


def step(full_task, message=20002):
    details = {"task": full_task.split("@")[-1], "full_task": full_task}
    return {"message": message, "payload": {"subtask": "ProcessTask", "details": details}}


def receipt(what, **details):
    return {"message": 20003, "payload": {"what": what, "details": details}}


def investment(daemon, **policy):
    flow = roguelike(daemon, {"account": "A", "policy": policy}, None, None)
    return flow, next(flow)


def lobby(status, theme="Phantom"):
    prefix = f"Planner@Roguelike@{theme}"
    return [step(f"{prefix}@SelectTheme"), step(f"{prefix}@{status}")]


@pytest.mark.parametrize("node", ["Saved", "Locked", "Tutorial"])
def test_stronghold_protects_unavailable_and_saved_sessions(node):
    daemon = Mock()
    flow = stronghold_protocol(daemon, {"account": "A"}, None, None)
    probe = next(flow)
    assert probe["tasks"][0]["params"]["task_names"] == ["Planner@Stronghold@Navigate"]
    saved = probe["graph"]["Planner@Stronghold@Saved"]
    assert saved["action"] == "DoNothing" and saved["next"] == []
    with pytest.raises(StopIteration) as end:
        flow.send([step(f"Planner@Stronghold@{node}")])
    assert end.value.value == "skipped"
    assert daemon.state.alert.call_args.args[1:] == ("A", "stronghold_protocol")


def test_stronghold_score_only_after_exact_entrance_and_settlement():
    def start():
        flow = stronghold_protocol(Mock(), {"account": "A"}, None, None)
        next(flow)
        return flow

    with pytest.raises(RuntimeError, match="入口"):
        start().send([step("Other@Ready"), step("Planner@Stronghold@Ready", 20001)])
    flow = start()
    ready = [step("Planner@Stronghold@Ready")]
    assert flow.send(ready) == [{"type": "StrongholdProtocol", "params": {"mode": "score"}}]
    with pytest.raises(RuntimeError, match="结算"):
        flow.send([step("MiniGame@SPA@Begin")])
    flow = start()
    flow.send(ready)
    with pytest.raises(StopIteration):
        flow.send([step("MiniGame@SPA@ReturnHome")])


@pytest.mark.parametrize("theme", THEMES)
def test_investment_probe_has_no_path_to_native_takeover(theme):
    flow, probe = investment(Mock(), roguelike={"theme": theme})
    prefix = f"Planner@Roguelike@{theme}"
    assert probe["tasks"] == [{"type": "Custom", "params": {"task_names": [f"{prefix}@ToHome"]}}]
    navigation = probe["graph"]
    for node in navigation.values():
        for edge in EDGES:
            assert set(node.get(edge, ())) <= navigation.keys() | {"Terminal-Entry"}
    select = navigation[f"{prefix}@SelectTheme"]
    assert select["baseTask"] == f"{theme}@Roguelike@SelectTheme"
    for state in ("Abandon", "Continue", "StartExplore"):
        name = f"{prefix}@{state}"
        assert name in select["next"]
        node = navigation[name]
        assert node["action"] == "DoNothing"
        assert node["baseTask"] == f"{theme}@Roguelike@{state}"
        assert f"{node['baseTask']}.png" in node["template"]
        assert all(node[edge] == [] for edge in EDGES)
    (task,) = flow.send(lobby("StartExplore", theme))
    assert task["type"] == "Roguelike"
    assert task["params"] == {
        "theme": theme,
        "mode": 1,
        "investment_enabled": True,
        "stop_when_investment_full": True,
    }
    with pytest.raises(StopIteration):
        flow.send([receipt("RoguelikeInvestmentReachFull")])


@pytest.mark.parametrize("state", ["Continue", "Abandon"])
def test_abandon_is_an_explicit_per_submission_permission(state):
    daemon = Mock()
    policy = {"roguelike": {"theme": "Sami", "allow_abandon": True}}
    for _ in range(2):  # A retry of this submission still needs a fresh lobby check.
        flow, _ = investment(daemon, **policy)
        (task,) = flow.send(lobby(state, "Sami"))
        assert task["params"]["theme"] == "Sami" and "allow_abandon" not in task["params"]
        flow.close()
    daemon.state.alert.assert_not_called()
    flow, _ = investment(daemon, core={"Roguelike": {"allow_abandon": True}})
    with pytest.raises(StopIteration) as end:
        flow.send(lobby(state))
    assert end.value.value == "skipped"
    assert daemon.state.alert.call_args.args[1:] == ("A", "roguelike")
    assert "Phantom" in daemon.state.alert.call_args.args[0]


@pytest.mark.parametrize(
    "events",
    [
        [],
        lobby("Continue", "Sami"),
        lobby("StartExplore")[1:],
        lobby("StartExplore") + lobby("Continue"),
        lobby("Cooldown"),
    ],
)
def test_uncertain_or_wrong_theme_blocks_even_authorized_investment(events):
    flow, _ = investment(Mock(), roguelike={"allow_abandon": True})
    with pytest.raises(RuntimeError):
        flow.send(events)


@pytest.mark.parametrize(
    "policy",
    [
        {"roguelike": {"allow_abandon": "true"}},
        {"roguelike": {"theme": "Phantom@Roguelike@Begin"}},
        {"core": {"Roguelike": {"theme": "Sami"}}},
        {"core": {"Roguelike": {"stop_when_investment_full": 1}}},
        {"core": {"Roguelike": {"investments_count": 0}}},
    ],
)
def test_invalid_mode_configuration_is_rejected_before_dispatch(policy):
    with pytest.raises(ValueError):
        investment(Mock(), **policy)


def test_ordinary_investment_and_unrelated_limits_do_not_prove_completion():
    flow, _ = investment(Mock())
    flow.send(lobby("StartExplore"))
    with pytest.raises(RuntimeError, match="未确认"):
        flow.send(
            [
                receipt("RoguelikeInvestment", deposit=300, count=5),
                receipt("RoguelikeInvestmentReachLimit", limit=5),
                receipt("ExceededLimit", full_task="Phantom@Roguelike@StartExplore"),
            ]
        )


@pytest.mark.parametrize(
    "limit",
    [
        receipt("RoguelikeInvestmentReachLimit", limit=10),
        receipt(
            "ExceededLimit", full_task="Phantom@Roguelike@StartExplore", exec_times=2, max_times=2
        ),
    ],
)
def test_explicit_core_limit_can_end_investment(limit):
    params = {
        "mode": 0,
        "investment_enabled": False,
        "investments_count": 10,
        "starts_count": 2,
        "stop_when_investment_full": False,
    }
    flow, _ = investment(Mock(), core={"Roguelike": params})
    (task,) = flow.send(lobby("StartExplore"))
    assert task["params"] == params | {"mode": 1, "theme": "Phantom", "investment_enabled": True}
    with pytest.raises(StopIteration):
        flow.send([limit])
