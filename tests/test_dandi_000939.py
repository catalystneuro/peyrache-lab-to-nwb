from datetime import datetime, timezone

import h5py
import pytest
from ndx_hed.utils.hed_nwb_validator import HedNWBValidator
from pynwb import NWBHDF5IO, NWBFile
from pynwb.epoch import TimeIntervals

from peyrache_lab_to_nwb.dandi_000939.convert_session import (
    add_sleep_state_meanings,
    export_with_sleep_state_meanings,
    load_metadata,
)

INTERVALS = [(1.0, 57.0, "wake"), (58.0, 68.0, "nrem"), (69.0, 144.0, "wake"), (1987.0, 1997.0, "rem")]


def _write_sleep_states_file(path, intervals=INTERVALS):
    """Write a file with a sleep_states table laid out like the published DANDI:000939 files."""
    nwbfile = NWBFile(
        session_description="test",
        identifier="test",
        session_start_time=datetime(2019, 9, 10, tzinfo=timezone.utc),
    )
    sleep_states = TimeIntervals(name="sleep_states", description="Sleep state intervals")
    sleep_states.add_column(name="state", description="Sleep state")
    counts = {}
    for start_time, stop_time, state in intervals:
        sleep_states.add_interval(start_time=start_time, stop_time=stop_time, state=state, tags=[str(counts.get(state, 0))])
        counts[state] = counts.get(state, 0) + 1
    nwbfile.add_time_intervals(sleep_states)
    with NWBHDF5IO(path, mode="w") as io:
        io.write(nwbfile)


def _append_meanings(path, metadata):
    with NWBHDF5IO(path, mode="r+") as io:
        nwbfile = io.read()
        add_sleep_state_meanings(nwbfile, metadata, type_map=io.manager.type_map)
        io.write(nwbfile)


def test_add_sleep_state_meanings_round_trip(tmp_path):
    path = tmp_path / "session.nwb"
    _write_sleep_states_file(path)
    metadata = load_metadata()
    _append_meanings(path, metadata)

    with NWBHDF5IO(path, mode="r") as io:
        nwbfile = io.read()
        sleep_states = nwbfile.intervals["sleep_states"]
        assert sleep_states.colnames == ("start_time", "stop_time", "state", "tags")
        assert list(sleep_states["state"][:]) == [state for *_, state in INTERVALS]

        meanings = sleep_states.get_meanings_for_column("state")
        assert meanings.name == "state_meanings"
        assert meanings.to_dataframe()[["value", "HED"]].values.tolist() == [
            ["wake", "Awake"],
            ["nrem", "Asleep"],
            ["rem", "Asleep, sc:Sleep-stage-REM"],
        ]

        hed_lab_metadata = nwbfile.get_lab_meta_data("hed_schema")
        assert hed_lab_metadata.hed_schema_version == '["8.4.0", "sc:score_2.1.0"]'
        assert HedNWBValidator(hed_lab_metadata).validate_file(nwbfile) == []

        references = nwbfile.external_resources.to_dataframe()
        assert dict(zip(references["key"], references["entity_id"])) == {
            "wake": "NBO:0000066",
            "nrem": "NBO:0000161",
            "rem": "NBO:0000159",
        }
        assert set(references["object_id"]) == {meanings["value"].object_id}


def test_add_sleep_state_meanings_rejects_unknown_state(tmp_path):
    path = tmp_path / "session.nwb"
    _write_sleep_states_file(path, intervals=[(1.0, 2.0, "wake"), (2.0, 3.0, "intermediate")])
    metadata = load_metadata()
    with pytest.raises(ValueError, match="intermediate"):
        _append_meanings(path, metadata)


def test_add_sleep_state_meanings_accepts_session_without_rem(tmp_path):
    """sub-A3728 ses-210309b has no REM period. The meanings still define all three states."""
    path = tmp_path / "session.nwb"
    _write_sleep_states_file(path, intervals=[(1.0, 57.0, "wake"), (58.0, 68.0, "nrem")])
    metadata = load_metadata()
    _append_meanings(path, metadata)

    with NWBHDF5IO(path, mode="r") as io:
        nwbfile = io.read()
        meanings = nwbfile.intervals["sleep_states"].get_meanings_for_column("state")
        assert list(meanings["value"][:]) == ["wake", "nrem", "rem"]
        assert HedNWBValidator(nwbfile.get_lab_meta_data("hed_schema")).validate_file(nwbfile) == []


def test_add_sleep_state_meanings_rejects_invalid_hed(tmp_path):
    path = tmp_path / "session.nwb"
    _write_sleep_states_file(path)
    metadata = load_metadata()
    metadata["SleepStateMeanings"]["states"]["rem"]["HED"] = "Asleep, sc:Sleep-stage-RME"
    with pytest.raises(ValueError, match="HED validation"):
        _append_meanings(path, metadata)


def test_export_caches_only_current_schemas(tmp_path):
    """The published files cache older schemas (core 2.9.0). The export must not carry them over."""
    source_path = tmp_path / "published.nwb"
    _write_sleep_states_file(source_path)
    with h5py.File(source_path, "r+") as file:
        specifications = file["specifications"]
        current_core_version = next(iter(specifications["core"]))
        file.copy(specifications["core"][current_core_version], specifications["core"], name="2.9.0")
    metadata = load_metadata()

    output_path = tmp_path / "annotated.nwb"
    export_with_sleep_state_meanings(source_path, output_path, metadata)

    with h5py.File(output_path, "r") as file:
        cached = {name: list(file["specifications"][name]) for name in file["specifications"]}
    assert cached["core"] == [current_core_version]
    assert all(len(versions) == 1 for versions in cached.values())
    assert "ndx-hed" in cached

    with NWBHDF5IO(output_path, mode="r") as io:
        nwbfile = io.read()
        sleep_states = nwbfile.intervals["sleep_states"]
        assert sleep_states.to_dataframe()[["start_time", "stop_time", "state"]].values.tolist() == [
            list(interval) for interval in INTERVALS
        ]
        assert sleep_states.get_meanings_for_column("state").name == "state_meanings"

    with h5py.File(source_path, "r") as file:
        assert sorted(file["specifications"]["core"]) == sorted(["2.9.0", current_core_version])
        assert "hed_schema" not in file["general"]
