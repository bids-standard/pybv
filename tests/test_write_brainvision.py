"""BrainVision writer tests."""

# Authors: pybv developers
# SPDX-License-Identifier: BSD-3-Clause

import itertools
import os
import re
from datetime import datetime, timedelta, timezone
from importlib.metadata import version

import mne
import neo
import numpy as np
import pytest
from numpy.testing import assert_allclose, assert_array_equal
from packaging.version import Version

from pybv.io import (
    SUPPORTED_FORMATS,
    SUPPORTED_VOLTAGE_SCALINGS,
    _check_data_in_range,
    _chk_fmt,
    _scale_data_to_unit,
    _write_bveeg_file,
    _write_vhdr_file,
    write_brainvision,
)

# create testing data
fname = "pybv"
rng = np.random.default_rng(1337)
n_chans = 10
ch_names = [f"ch_{i}" for i in range(n_chans)]
sfreq = 1000
n_seconds = 5
n_times = n_seconds * sfreq
event_times = np.arange(1, 5)
events_array = np.column_stack([event_times * sfreq, [1, 1, 2, 2]]).astype(int)
events = [
    {
        "onset": 1,
        "duration": 10,
        "description": 1,
        "type": "Stimulus",
        "channels": "all",
    },
    {
        "onset": 0,
        "description": "Some string :-)",
        "type": "Comment",
        "channels": "ch_1",
    },
    {
        "onset": 1000,
        "description": 2,
        "type": "Response",
        "channels": ["ch_1", "ch_2"],
    },
    {
        "onset": 200,
        "description": 1234,
        "channels": [],
    },
]
# scale random data to reasonable EEG signal magnitude in V
data = rng.normal(size=(n_chans, n_times)) * 10 * 1e-6

# add reference channel
ref_ch_name = ch_names[-1]
data[-1, :] = 0.0


def test_non_stim_resp_event_first(tmpdir):
    """Test that events are handled well regardless of which type comes first."""
    kwargs = dict(
        data=data,
        sfreq=sfreq,
        ch_names=ch_names,
        fname_base=fname,
        folder_out=tmpdir,
        overwrite=True,
    )
    for i in itertools.permutations(range(len(events))):
        ev = list(np.array(events)[list(i)])
        write_brainvision(**kwargs, events=ev)


@pytest.mark.parametrize(
    "events_errormsg",
    [
        ({}, "events must be an array, a list of dict, or None"),
        (rng.normal(size=(10, 20, 30)), "When array, events must be 2D, but got 3"),
        (
            rng.normal(size=(10, 4)),
            "When array, events must have 2 or 3 columns, but got: 4",
        ),
        (
            np.array([i for i in "abcd"]).reshape(2, -1),
            "When array, all entries in events must be int",
        ),
        (events_array, ""),
        (None, ""),
        (np.arange(90).reshape(30, 3), ""),
    ],
)
def test_bv_writer_events_array(tmpdir, events_errormsg):
    """Test that all array-based event options work without throwing an error."""
    kwargs = dict(
        data=data, sfreq=sfreq, ch_names=ch_names, fname_base=fname, folder_out=tmpdir
    )

    ev, errormsg = events_errormsg
    if errormsg:
        with pytest.raises(ValueError, match=errormsg):
            write_brainvision(**kwargs, events=ev)
    else:
        write_brainvision(**kwargs, events=ev)


@pytest.mark.parametrize(
    "events_errormsg",
    [
        ([{}, {"onset": 1}], "must have the keys 'onset' and 'description'"),
        (
            [{"onset": 1, "description": 2}, np.ones(12)],
            "events must be a list of dict",
        ),
        ([{"onset": "1", "description": 2}], "events: `onset` must be int"),
        (
            [{"onset": -1, "description": 2}],
            r"events: at least one onset sample is not in range of data \(0-4999\)",
        ),
        (
            [{"onset": 100, "description": 1, "duration": -1}],
            "events: at least one duration is negative.",
        ),
        (
            [{"onset": 100, "description": 1, "duration": 4901}],
            "events: at least one event has a duration that exceeds",
        ),
        (
            [{"onset": 1, "description": 1, "duration": np.uint16(65535)}],
            "events: at least one event has a duration that exceeds",
        ),
        (
            [{"onset": 1, "description": 2, "type": "bogus"}],
            "`type` must be one of",
        ),
        (
            [{"onset": 1, "description": "bogus"}],
            "when `type` is Stimulus, `description` must be non-negative int",
        ),
        (
            [{"onset": 1, "description": {}, "type": "Comment"}],
            "when `type` is Comment, `description` must be str or int",
        ),
        (
            [{"onset": 1, "description": -1}],
            "when `type` is Stimulus, descriptions must be non-negative ints.",
        ),
        (
            [{"onset": 1, "description": 1, "channels": "bogus"}],
            "found channel .* bogus",
        ),
        (
            [{"onset": 1, "description": 1, "channels": ["ch_1", "ch_1"]}],
            "events: found duplicate channel names",
        ),
        (
            [{"onset": 1, "description": 1, "channels": ["ch_1", "ch_2"]}],
            "warn___feature may not be supported",
        ),
        (
            [{"onset": 1, "description": 1, "channels": 1}],
            "events: `channels` must be str or list of str",
        ),
        (
            [{"onset": 1, "description": 1, "channels": [{}]}],
            "be list of str or list of int corresponding to ch_names",
        ),
        ([], ""),
        (events, "warn___you specified at least one event that impacts more than one"),
    ],
)
def test_bv_writer_events_list_of_dict(tmpdir, events_errormsg):
    """Test that events are written properly when list of dict."""
    kwargs = dict(
        data=data, sfreq=sfreq, ch_names=ch_names, fname_base=fname, folder_out=tmpdir
    )

    ev, errormsg = events_errormsg
    if errormsg.startswith("warn"):
        warnmsg = errormsg.split("___")[-1]
        with pytest.warns(UserWarning, match=warnmsg):
            write_brainvision(**kwargs, events=ev)
    elif len(errormsg) > 0:
        with pytest.raises(ValueError, match=errormsg):
            write_brainvision(**kwargs, events=ev)
    else:
        write_brainvision(**kwargs, events=ev)


@pytest.mark.parametrize("dtype", [np.int16, np.uint16])
def test_numpy_event_onset(tmp_path, dtype):
    """Keep the last event when its one-based position exceeds the input dtype."""
    last = np.iinfo(dtype).max
    write_brainvision(
        data=np.zeros((1, last + 1)),
        sfreq=sfreq,
        ch_names=["Fz"],
        fname_base=fname,
        folder_out=tmp_path,
        events=[dict(onset=dtype(last), description=1)],
    )
    raw = mne.io.read_raw_brainvision(tmp_path / f"{fname}.vhdr")
    assert_array_equal(raw.annotations.onset, [last / sfreq])


def test_kw_only_args(tmpdir):
    """Test that keyword only arguments are allowed."""
    msg = r"write_brainvision\(\) takes 0 positional arguments"
    with pytest.raises(TypeError, match=msg):
        write_brainvision(data, sfreq, ch_names, fname, folder_out=tmpdir)


def test_bv_writer_inputs(tmpdir):
    """Test data, channels, sfreq, resolution, ref_ch_names, and overwrite."""
    with pytest.raises(ValueError, match="data must be np.ndarray"):
        write_brainvision(
            data=[1, 2, 3],
            sfreq=sfreq,
            ch_names=ch_names,
            fname_base=fname,
            folder_out=tmpdir,
        )
    with pytest.raises(ValueError, match="data must be 2D: shape"):
        write_brainvision(
            data=rng.normal(size=(3, 3, 3)),
            sfreq=sfreq,
            ch_names=ch_names,
            fname_base=fname,
            folder_out=tmpdir,
        )
    with pytest.raises(ValueError, match="Number of channels in data"):
        write_brainvision(
            data=data[1:, :],
            sfreq=sfreq,
            ch_names=ch_names,
            fname_base=fname,
            folder_out=tmpdir,
        )
    with pytest.raises(ValueError, match="Channel names must be unique"):
        write_brainvision(
            data=data[0:2, :],
            sfreq=sfreq,
            ch_names=["b", "b"],
            fname_base=fname,
            folder_out=tmpdir,
        )
    with pytest.raises(ValueError, match="ch_names must be a list of str."):
        write_brainvision(
            data=data[0:2, :],
            sfreq=sfreq,
            ch_names=["b", 2.3],
            fname_base=fname,
            folder_out=tmpdir,
        )
    with pytest.raises(ValueError, match="sfreq must be one of "):
        write_brainvision(
            data=data,
            sfreq="100",
            ch_names=ch_names,
            fname_base=fname,
            folder_out=tmpdir,
        )
    with pytest.raises(ValueError, match="Resolution should be numeric, is"):
        write_brainvision(
            data=data,
            sfreq=sfreq,
            ch_names=ch_names,
            fname_base=fname,
            folder_out=tmpdir,
            resolution="y",
        )
    with pytest.raises(ValueError, match="Resolution should be > 0"):
        write_brainvision(
            data=data,
            sfreq=sfreq,
            ch_names=ch_names,
            fname_base=fname,
            folder_out=tmpdir,
            resolution=0,
        )
    with pytest.raises(ValueError, match="Resolution should be one or n_chan"):
        write_brainvision(
            data=data,
            sfreq=sfreq,
            ch_names=ch_names,
            fname_base=fname,
            folder_out=tmpdir,
            resolution=np.arange(n_chans - 1),
        )
    with pytest.raises(ValueError, match="overwrite must be a boolean"):
        write_brainvision(
            data=data[1:, :],
            sfreq=sfreq,
            ch_names=ch_names,
            fname_base=fname,
            folder_out=tmpdir,
            overwrite=1,
        )
    with pytest.raises(ValueError, match="number of reference channel names"):
        write_brainvision(
            data=data,
            sfreq=sfreq,
            ch_names=ch_names,
            ref_ch_names=["foo", "bar"],
            fname_base=fname,
            folder_out=tmpdir,
        )
    # passing data that's not all-zero for a reference channel should raise an exception
    data_ = data.copy()
    data_[ch_names.index(ref_ch_name), :] = 5
    with pytest.raises(ValueError, match="reference channel.*not.*zero"):
        write_brainvision(
            data=data_,
            sfreq=sfreq,
            ch_names=ch_names,
            ref_ch_names=ref_ch_name,
            fname_base=fname,
            folder_out=tmpdir,
        )
    # empty str is a reserved value for ref_ch_names
    with pytest.raises(ValueError, match="Empty strings are reserved values"):
        _ref_ch_names = [""] + ch_names[1:]
        write_brainvision(
            data=data_,
            sfreq=sfreq,
            ch_names=ch_names,
            ref_ch_names=_ref_ch_names,
            fname_base=fname,
            folder_out=tmpdir,
        )
    # try ambiguous list of dict events with "all" ch
    with pytest.raises(ValueError, match="Found channel named 'all'.*ambiguous"):
        write_brainvision(
            data=data[:1, :],
            sfreq=sfreq,
            ch_names=["all"],
            fname_base=fname,
            folder_out=tmpdir,
            events=events,
        )


def test_bv_bad_format(tmpdir):
    """Test that bad formats throw an error."""
    vhdr_fname = tmpdir / fname + ".vhdr"
    vmrk_fname = tmpdir / fname + ".vmrk"
    eeg_fname = tmpdir / fname + ".eeg"

    with pytest.raises(ValueError, match="Orientation bad not supported"):
        _write_vhdr_file(
            vhdr_fname=vhdr_fname,
            vmrk_fname=vmrk_fname,
            eeg_fname=eeg_fname,
            data=data,
            sfreq=sfreq,
            ch_names=ch_names,
            ref_ch_names=None,
            orientation="bad",
            format="binary_float32",
            resolution=1e-6,
            units=["V"] * n_chans,
        )
    with pytest.raises(ValueError, match="Data format bad not supported"):
        _write_vhdr_file(
            vhdr_fname=vhdr_fname,
            vmrk_fname=vmrk_fname,
            eeg_fname=eeg_fname,
            data=data,
            sfreq=sfreq,
            ch_names=ch_names,
            ref_ch_names=None,
            orientation="multiplexed",
            format="bad",
            resolution=1e-6,
            units=["V"] * n_chans,
        )
    with pytest.raises(ValueError, match="Orientation bad not supported"):
        _write_bveeg_file(
            eeg_fname,
            data=data,
            orientation="bad",
            format="bad",
            resolution=1e-6,
            units=["µV"] * n_chans,
        )
    with pytest.raises(ValueError, match="Data format bad not supported"):
        _write_bveeg_file(
            eeg_fname,
            data=data,
            orientation="multiplexed",
            format="bad",
            resolution=1e-6,
            units=["µV"] * n_chans,
        )


@pytest.mark.parametrize(
    "meas_date,match",
    [
        (1, "`meas_date` must be of type str, datetime"),
        ("", "Got a str for `meas_date`, but it was"),
        ("1973", "Got a str for `meas_date`, but it was"),
    ],
)
def test_bad_meas_date(tmpdir, meas_date, match):
    """Test that bad measurement dates raise errors."""
    with pytest.raises(ValueError, match=match):
        write_brainvision(
            data=data,
            sfreq=sfreq,
            ch_names=ch_names,
            fname_base=fname,
            folder_out=tmpdir,
            meas_date=meas_date,
        )


@pytest.mark.parametrize(
    "ch_names_tricky",
    [
        [ch + " f o o" for ch in ch_names],
        [ch + ",foo" for ch in ch_names],
    ],
)
def test_comma_in_ch_name(tmpdir, ch_names_tricky):
    """Test that writing channel names with special characters works."""
    mne = pytest.importorskip("mne", minversion="1.0")
    # write and read data to BV format
    write_brainvision(
        data=data,
        sfreq=sfreq,
        ch_names=ch_names_tricky,
        fname_base=fname,
        folder_out=tmpdir,
    )
    vhdr_fname = tmpdir / fname + ".vhdr"
    raw_written = mne.io.read_raw_brainvision(vhdr_fname=vhdr_fname, preload=True)

    assert ch_names_tricky == raw_written.ch_names  # channels

    assert_allclose(data, raw_written._data)  # data round-trip


@pytest.mark.parametrize(
    "meas_date, ref_ch_names",
    [("20000101120000000000", ref_ch_name), (datetime(2000, 1, 1, 12, 0, 0, 0), None)],
)
def test_write_read_cycle(tmpdir, meas_date, ref_ch_names):
    """Test that a write/read cycle produces identical data."""
    # First fail writing due to wrong unit
    unsupported_unit = "rV"
    with pytest.warns(UserWarning, match="Encountered unsupported non-voltage unit"):
        write_brainvision(
            data=data,
            sfreq=sfreq,
            ch_names=ch_names,
            ref_ch_names=ref_ch_names,
            fname_base=fname,
            folder_out=tmpdir,
            unit=unsupported_unit,
            overwrite=True,
        )

    # write and read data to BV format
    # ensure that greek small letter mu gets converted to micro sign
    with pytest.warns(UserWarning, match="Encountered small Greek letter mu"):
        write_brainvision(
            data=data,
            sfreq=sfreq,
            ch_names=ch_names,
            ref_ch_names=ref_ch_names,
            fname_base=fname,
            folder_out=tmpdir,
            events=events_array,
            resolution=np.power(10.0, -np.arange(10)),
            unit="μV",
            meas_date=meas_date,
            overwrite=True,
        )
    vhdr_fname = tmpdir / fname + ".vhdr"
    raw_written = mne.io.read_raw_brainvision(vhdr_fname=vhdr_fname, preload=True)

    if Version(version("mne")).release < (1, 10):
        # delete the first annotation because it's just marking a new segment
        # (this is fixed in MNE-Python 1.10 or later)
        raw_written.annotations.delete(0)
    # convert our annotations to events
    events_written, event_id = mne.events_from_annotations(raw_written)

    # sfreq
    assert sfreq == raw_written.info["sfreq"]

    # event timing should be exactly the same
    assert_array_equal(events_array[:, 0], events_written[:, 0])
    assert_array_equal(events_array[:, 1], events_written[:, 2])

    assert len(event_id) == 2  # there should be two unique event types

    assert_allclose(data, raw_written._data)  # data round-trip

    assert_array_equal(ch_names, raw_written.ch_names)  # channels

    # measurement dates must match
    assert raw_written.info["meas_date"] == datetime(
        2000, 1, 1, 12, 0, 0, 0, tzinfo=timezone.utc
    )


@pytest.mark.parametrize(
    "offset", [timedelta(hours=-6), timedelta(hours=5, minutes=30)]
)
def test_aware_meas_date(tmp_path, offset):
    """A recording and its annotations should keep their absolute start time."""
    start = datetime(2024, 3, 1, 1, 30, 0, 123456, tzinfo=timezone(offset))
    write_brainvision(
        data=np.zeros((1, 10)),
        sfreq=sfreq,
        ch_names=["Cz"],
        fname_base=fname,
        folder_out=tmp_path,
        meas_date=start,
        events=np.array([[1, 7]]),
    )
    raw = mne.io.read_raw_brainvision(tmp_path / f"{fname}.vhdr")
    assert raw.info["meas_date"] == start
    assert raw.annotations.orig_time == start


resolutions = np.logspace(0, -9, 10)
resolutions = np.hstack((resolutions, [np.pi, 0.5, 0.27e-6, 13]))


@pytest.mark.filterwarnings("ignore:Encountered unsupported voltage units")
@pytest.mark.filterwarnings("ignore:Encountered small Greek letter mu")
@pytest.mark.parametrize("format", SUPPORTED_FORMATS.keys())
@pytest.mark.parametrize("resolution", resolutions)
@pytest.mark.parametrize("unit", SUPPORTED_VOLTAGE_SCALINGS)
def test_format_resolution_unit(tmpdir, format, resolution, unit):  # noqa: A002
    """Test different combinations of formats, resolutions, and units.

    This test would raise warnings for several cases of "unit" ("Encountered unsupported
    voltage units"), and a specific warning if "unit" is "uV" ("Encountered small Greek
    letter mu"). We ignore those warnings throughout the test.

    Each run of the test is furthermore expected to exit early with a ValueError for
    combinations of "resolution" and "format" that would result in data that cannot
    accurately be written.
    """
    # check whether this test will be numerically possible
    tmpdata = _scale_data_to_unit(data.copy(), [unit] * n_chans)
    tmpdata = tmpdata * np.atleast_2d(1 / resolution).T
    _, dtype = _chk_fmt(format)
    data_will_fit = _check_data_in_range(tmpdata, dtype)

    kwargs = dict(
        data=data,
        sfreq=sfreq,
        ch_names=ch_names,
        fname_base=fname,
        folder_out=tmpdir,
        resolution=resolution,
        unit=unit,
        fmt=format,
    )

    if not data_will_fit:
        # end this test early
        match = f"can not be represented in '{format}' given"
        with pytest.raises(ValueError, match=match):
            write_brainvision(**kwargs)
        return

    write_brainvision(**kwargs)
    vhdr_fname = tmpdir / fname + ".vhdr"
    raw_written = mne.io.read_raw_brainvision(vhdr_fname=vhdr_fname, preload=True)

    # check that the correct units were written in the BV file
    orig_units = [u for key, u in raw_written._orig_units.items()]
    assert len(set(orig_units)) == 1
    if unit is not None:
        assert orig_units[0] == unit.replace("u", "µ")

    # MNE returns volts. Allow at most half a resolution step for int16.
    if format == "binary_int16":
        half_step = 0.5 * resolution / SUPPORTED_VOLTAGE_SCALINGS[unit]
        assert_allclose(raw_written.get_data(), data, atol=half_step, rtol=0)
    else:
        assert_allclose(raw_written.get_data(), data)


@pytest.mark.parametrize(
    "fmt, dtype, limits",
    [
        ("binary_int16", "<i2", np.iinfo(np.int16)),
        ("binary_float32", "<f4", np.finfo(np.float32)),
    ],
)
def test_format_limits(tmp_path, fmt, dtype, limits):
    """Accept both endpoints and reject values just outside the range."""
    samples = np.array([limits.min, limits.max], dtype=float)
    kwargs = dict(
        sfreq=sfreq,
        ch_names=["Fz"],
        fname_base=fname,
        folder_out=tmp_path,
        fmt=fmt,
        resolution=1e6,  # unit scale avoids rounding back to the endpoints
    )
    if fmt == "binary_int16":
        outside = samples + [-1, 1]  # anything closer can round to an endpoint
    else:
        outside = np.nextafter(samples, [-np.inf, np.inf])
    for sample in outside:
        with pytest.raises(ValueError, match="can not be represented"):
            write_brainvision(data=np.array([[sample]]), **kwargs)

    write_brainvision(data=samples[np.newaxis], **kwargs)
    assert_array_equal(np.fromfile(tmp_path / f"{fname}.eeg", dtype=dtype), samples)


@pytest.mark.parametrize(
    "fmt, sample",
    [
        ("binary_int16", 1e-6),
        ("binary_int16", 4e-3),
        ("binary_float32", 1e32),
        ("binary_float32", -1e32),
    ],
)
def test_nan_range_check(tmp_path, fmt, sample):
    """A NaN cannot be stored as int16 or hide an overflow on another channel."""
    with pytest.raises(ValueError, match="can not be represented"):
        write_brainvision(
            data=np.array([[sample, 0.0], [np.nan, 0.0]]),
            sfreq=sfreq,
            ch_names=["Fz", "Cz"],
            fname_base=fname,
            folder_out=tmp_path,
            fmt=fmt,
        )
    assert not any(tmp_path.iterdir())


@pytest.mark.filterwarnings("error:All-NaN slice encountered")
@pytest.mark.parametrize("sample", [1e-6, np.nan])
def test_float32_nan_roundtrip(tmp_path, sample):
    """Float32 retains missing samples, including an all-NaN recording."""
    data = np.array([[sample, np.nan]])
    write_brainvision(
        data=data, sfreq=sfreq, ch_names=["Fz"], fname_base=fname, folder_out=tmp_path
    )
    raw = mne.io.read_raw_brainvision(tmp_path / f"{fname}.vhdr", preload=True)
    assert_allclose(raw.get_data(), data)


@pytest.mark.parametrize(
    "data, resolution, expected",
    [
        (np.array([2.1e-6, -2.1e-6]), 0.1, [21, -21]),
        (np.array([1e-6, -1e-6], dtype=np.float32), 1.0, [1, -1]),
        (np.array([-2.5e-6, -1.5e-6, 0.5e-6, 1.5e-6, 2.5e-6]), 1.0, [-2, -2, 0, 2, 2]),
        # full-scale samples land just outside the int16 range before rounding
        (np.array([-32768, 32767]) * 0.11 / 1e6, 0.11, [-32768, 32767]),
    ],
)
def test_int16_rounding(tmp_path, data, resolution, expected):
    """Preserve whole steps despite roundoff and round half steps to even."""
    write_brainvision(
        data=data[np.newaxis],
        sfreq=sfreq,
        ch_names=["Fz"],
        fname_base=fname,
        folder_out=tmp_path,
        fmt="binary_int16",
        resolution=resolution,
    )
    samples = np.fromfile(tmp_path / f"{fname}.eeg", dtype="<i2")
    assert_array_equal(samples, expected)


@pytest.mark.parametrize("sfreq", [100, 125, 128, 500, 512, 1000, 1024, 512.1])
def test_sampling_frequencies(tmpdir, sfreq):
    """Test different sampling frequencies."""
    # sampling frequency gets written as sampling interval
    write_brainvision(
        data=data, sfreq=sfreq, ch_names=ch_names, fname_base=fname, folder_out=tmpdir
    )
    vhdr_fname = tmpdir / fname + ".vhdr"
    raw_written = mne.io.read_raw_brainvision(vhdr_fname=vhdr_fname, preload=True)
    assert_allclose(sfreq, raw_written.info["sfreq"])


@pytest.mark.parametrize("unit", SUPPORTED_VOLTAGE_SCALINGS)
def test_write_multiple_units(tmpdir, unit):
    """Test writing data with a list of units."""
    wrong_num_units = [unit]
    with pytest.raises(ValueError, match="Number of channels in unit"):
        write_brainvision(
            data=data,
            sfreq=sfreq,
            ch_names=ch_names,
            fname_base=fname,
            folder_out=tmpdir,
            unit=wrong_num_units,
        )

    expect_warn = unit in ["V", "mV", "nV", "uV"]
    expect_match = "Converting" if unit == "uV" else "unsupported"

    # write brain vision file
    vhdr_fname = tmpdir / fname + ".vhdr"
    kwargs = dict(
        data=data,
        sfreq=sfreq,
        ch_names=ch_names,
        fname_base=fname,
        folder_out=tmpdir,
        unit=[unit] * n_chans,
    )
    if expect_warn:
        with pytest.warns(UserWarning, match=expect_match):
            write_brainvision(**kwargs)
    else:
        write_brainvision(**kwargs)
    raw_written = mne.io.read_raw_brainvision(vhdr_fname=vhdr_fname, preload=True)

    # check round-trip works
    absolute_tolerance = 0
    assert_allclose(data, raw_written.get_data(), atol=absolute_tolerance)

    # check that the correct units were written in the BV file
    orig_units = [u for key, u in raw_written._orig_units.items()]
    assert len(set(orig_units)) == 1
    assert orig_units[0] == unit.replace("u", "µ")

    # now write with different units across all channels
    other_unit = "mV" if unit != "mV" else "V"
    units = [unit] * (n_chans // 2)
    units.extend([other_unit] * (n_chans // 2))

    # write file and read back in, we always expect a warning here
    kwargs["unit"] = units
    kwargs["overwrite"] = True
    with pytest.warns(UserWarning, match="unsupported"):
        write_brainvision(**kwargs)

    raw_written = mne.io.read_raw_brainvision(vhdr_fname=vhdr_fname, preload=True)

    # check that the correct units were written in the BV file
    orig_units = [u for key, u in raw_written._orig_units.items()]
    assert len(set(orig_units)) == 2
    assert all(
        [orig_units[idx] == unit.replace("u", "µ") for idx in range(n_chans // 2)]
    )
    assert all(
        [
            orig_units[-idx] == other_unit.replace("u", "µ")
            for idx in range(1, n_chans // 2 + 1)
        ]
    )


@pytest.mark.parametrize(
    "field, value",
    [
        ("ch_names", ["Fz", "Cz\nref"]),
        ("ref_ch_names", "left\rright"),
        ("unit", ["µV", "µV\r\n"]),
        ("fname_base", "rest\nrun"),
    ],
)
def test_newline_in_header(tmp_path, field, value):
    """Reject line breaks before writing any part of the recording."""
    kwargs = dict(ch_names=["Fz", "Cz"], fname_base=fname, folder_out=tmp_path)
    kwargs[field] = value
    with pytest.raises(ValueError, match=f"{field} must not contain newlines"):
        write_brainvision(data=data[:2], sfreq=sfreq, **kwargs)
    assert not any(tmp_path.iterdir())


def test_unit_whitespace(tmp_path):
    """Scale padded voltage units consistently without editing the caller's list."""
    units = ["µV ", "\tµV", "uV"]
    with pytest.warns(UserWarning, match="Converting"):
        write_brainvision(
            data=data[:3],
            sfreq=sfreq,
            ch_names=ch_names[:3],
            fname_base=fname,
            folder_out=tmp_path,
            unit=units,
        )
    raw = mne.io.read_raw_brainvision(tmp_path / f"{fname}.vhdr", preload=True)
    assert_allclose(raw.get_data(), data[:3])
    assert list(raw._orig_units.values()) == ["µV"] * 3
    assert units == ["µV ", "\tµV", "uV"]


def test_write_unsupported_units(tmpdir):
    """Test writing data with a list of possibly unsupported BV units."""
    unit = "V"  # supported test unit
    units = [unit] * n_chans
    units[-1] = "°C"

    # write brain vision file
    vhdr_fname = tmpdir / (fname + ".vhdr")
    with pytest.warns(UserWarning, match="Encountered unsupported non-voltage unit"):
        write_brainvision(
            data=data,
            sfreq=sfreq,
            ch_names=ch_names,
            fname_base=fname,
            folder_out=tmpdir,
            unit=units,
        )
    raw_written = mne.io.read_raw_brainvision(vhdr_fname=vhdr_fname, preload=True)

    # check round-trip works
    absolute_tolerance = 0
    assert_allclose(data, raw_written.get_data(), atol=absolute_tolerance)

    # check that the correct units were written in the BV file
    orig_units = [u for key, u in raw_written._orig_units.items()]
    assert len(set(orig_units)) == 2
    assert all([orig_units[idx] == unit for idx in range(n_chans - 1)])
    assert orig_units[-1] == "°C"


@pytest.mark.parametrize(
    "ref_ch_names", (None, ref_ch_name, [ref_ch_name] * n_chans, "foobar")
)
def test_ref_ch(tmpdir, ref_ch_names):
    """Test reference channel writing."""
    # these are the default values
    resolution = "0.1"
    unit = "µV"
    vhdr_fname = tmpdir / fname + ".vhdr"

    write_brainvision(
        data=data,
        sfreq=sfreq,
        ch_names=ch_names,
        ref_ch_names=ref_ch_name,
        fname_base=fname,
        folder_out=tmpdir,
    )

    vhdr = vhdr_fname.read_text(encoding="utf-8")
    regexp = f"Ch.*=ch.*,{ref_ch_name},{resolution},{unit}"
    matches = re.findall(pattern=regexp, string=vhdr)
    assert len(matches) == len(ch_names)


def test_cleanup(tmpdir):
    """Test cleaning up intermediate data upon a writing failure."""
    folder_out = tmpdir / "my_output"
    with pytest.raises(ValueError, match="Data format binary_float999"):
        write_brainvision(
            data=data,
            sfreq=sfreq,
            ch_names=ch_names,
            fname_base=fname,
            folder_out=folder_out,
            fmt="binary_float999",
        )
    assert not (folder_out).exists()
    assert not (folder_out / fname + ".eeg").exists()
    assert not (folder_out / fname + ".vmrk").exists()
    assert not (folder_out / fname + ".vhdr").exists()

    # if folder already existed before erroneous writing, it is not deleted
    os.makedirs(folder_out)
    with pytest.raises(ValueError, match="Data format binary_float999"):
        write_brainvision(
            data=data,
            sfreq=sfreq,
            ch_names=ch_names,
            fname_base=fname,
            folder_out=folder_out,
            fmt="binary_float999",
        )
    assert folder_out.exists()

    # but all other (incomplete/erroneous) files are deleted
    assert not (folder_out / fname + ".eeg").exists()
    assert not (folder_out / fname + ".vmrk").exists()
    assert not (folder_out / fname + ".vhdr").exists()


def test_failed_overwrite(tmp_path):
    """Keep all three original files when the replacement data are out of range."""
    kwargs = dict(sfreq=sfreq, ch_names=ch_names, fname_base=fname, folder_out=tmp_path)
    write_brainvision(data=data, **kwargs)
    original = {p.name: p.read_bytes() for p in tmp_path.iterdir()}

    # Reject out-of-range samples before writing the EEG file.
    with pytest.raises(ValueError, match="can not be represented"):
        write_brainvision(data=data + 1, fmt="binary_int16", overwrite=True, **kwargs)
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == original


@pytest.mark.parametrize(
    "key, value",
    [
        ("sfreq", 0),
        ("sfreq", -1),
        ("sfreq", np.nan),
        ("sfreq", np.inf),
        ("sfreq", 1e-307),  # sampling interval overflows
        ("resolution", np.nan),
        ("resolution", np.inf),
        ("resolution", np.array([0.1, np.nan])),
        ("resolution", np.array([0.1, 1e-303])),  # unit conversion overflows
        ("resolution", np.array([0.1, 1e-310])),  # reciprocal overflows
        ("resolution", 1 + 1j),
    ],
)
def test_invalid_recording_scales(tmp_path, key, value):
    """Reject invalid timing and scaling before replacing any recording files."""
    kwargs = dict(
        sfreq=sfreq, ch_names=ch_names[:2], fname_base=fname, folder_out=tmp_path
    )
    samples = data[:2].copy()
    samples[1] = 0  # An infinite scale would turn a zero reference into NaNs.
    write_brainvision(data=samples, events=events_array, **kwargs)
    original = {p.name: p.read_bytes() for p in tmp_path.iterdir()}

    kwargs[key] = value
    with pytest.raises(ValueError, match=f"(?i){key}"):
        write_brainvision(data=-samples, overwrite=True, **kwargs)
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == original


@pytest.mark.parametrize(
    "fmt, dtype, resolution",
    [
        ("binary_int16", "<i2", np.array([0.1, 0.25], dtype=np.float16)),
        ("binary_float32", "<f4", np.array([0.12, 0.25], dtype=np.float32)),
    ],
)
def test_resolution_precision(tmp_path, fmt, dtype, resolution):
    """Preserve whole steps when the resolution has a low-precision reciprocal."""
    counts = np.array([[3, 8192, -32768, 32767], [1, -1, 0, 2]])
    samples = counts * resolution.astype(float)[:, np.newaxis] / 1e6
    write_brainvision(
        data=samples,
        sfreq=sfreq,
        ch_names=["Fz", "Cz"],
        fname_base=fname,
        folder_out=tmp_path,
        fmt=fmt,
        resolution=resolution,
    )
    stored = np.fromfile(tmp_path / f"{fname}.eeg", dtype=dtype)
    assert_array_equal(stored, counts.T.ravel())


def test_small_resolution(tmp_path):
    """A valid resolution can have a reciprocal too large for float16."""
    samples = np.array([[1e-6, -2e-6], [0.0, 0.0]])
    write_brainvision(
        data=samples,
        sfreq=sfreq,
        ch_names=["Fz", "Ref"],
        ref_ch_names="Ref",
        fname_base=fname,
        folder_out=tmp_path,
        resolution=np.array([1e-6, 1e-6], dtype=np.float16),
    )
    raw = mne.io.read_raw_brainvision(tmp_path / f"{fname}.vhdr", preload=True)
    assert_allclose(raw.get_data(), samples)


def test_overwrite(tmpdir):
    """Test overwriting behavior."""
    write_brainvision(
        data=data,
        sfreq=sfreq,
        ch_names=ch_names,
        fname_base=fname,
        folder_out=tmpdir,
        overwrite=False,
    )

    with pytest.raises(IOError, match="File already exists"):
        write_brainvision(
            data=data,
            sfreq=sfreq,
            ch_names=ch_names,
            fname_base=fname,
            folder_out=tmpdir,
            overwrite=False,
        )


@pytest.mark.parametrize("description", ["trial,500", "left, right, rest"])
def test_commas_in_comment(tmp_path, description):
    """Commas in a comment must not shift the marker's timing fields."""
    event = dict(type="Comment", description=description, onset=100, duration=20)
    write_brainvision(
        data=data,
        sfreq=sfreq,
        ch_names=ch_names,
        fname_base=fname,
        folder_out=tmp_path,
        events=[event],
    )
    raw = mne.io.read_raw_brainvision(tmp_path / f"{fname}.vhdr")
    assert_array_equal(raw.annotations.description, [f"Comment/{description}"])
    assert_array_equal(raw.annotations.onset, [100 / sfreq])
    assert_array_equal(raw.annotations.duration, [20 / sfreq])


@pytest.mark.parametrize("description", ["a\nb", "a\rb", "a\r\nb", "a\n"])
def test_newline_in_comment(tmp_path, description):
    """Validate every comment before creating the output directory."""
    folder_out = tmp_path / "recording"
    comments = [
        dict(type="Comment", description="first, valid", onset=0),
        dict(type="Comment", description=description, onset=100),
    ]
    with pytest.raises(ValueError, match="must not contain newlines"):
        write_brainvision(
            data=data,
            sfreq=sfreq,
            ch_names=ch_names,
            fname_base=fname,
            folder_out=folder_out,
            events=comments,
        )
    assert not folder_out.exists()


@pytest.mark.parametrize("description", [1234, 10**20])
def test_integer_comment_preserves_trigger_codes(tmp_path, description):
    """An integer comment must not change how MNE reads unrelated triggers."""
    write_brainvision(
        data=np.zeros((1, 10)),
        sfreq=sfreq,
        ch_names=["Cz"],
        fname_base=fname,
        folder_out=tmp_path,
        events=[
            dict(onset=1, description=7),
            dict(onset=2, type="Response", description=23),
            dict(onset=3, type="Comment", description=description),
        ],
    )
    raw = mne.io.read_raw_brainvision(tmp_path / f"{fname}.vhdr")
    assert_array_equal(
        raw.annotations.description,
        ["Stimulus/S  7", "Response/R 23", f"Comment/{description}"],
    )
    triggers, _ = mne.events_from_annotations(raw)
    # MNE adds 1000 to BrainVision response codes.
    assert_array_equal(triggers[:2, 2], [7, 1023])


def test_event_writing(tmpdir):
    """Test writing some advanced event specifications."""
    kwargs = dict(
        data=data, sfreq=sfreq, ch_names=ch_names, fname_base=fname, folder_out=tmpdir
    )

    with pytest.warns(UserWarning, match="Such events will be written to .vmrk"):
        write_brainvision(**kwargs, events=events)

    vhdr_fname = tmpdir / fname + ".vhdr"
    raw = mne.io.read_raw_brainvision(vhdr_fname=vhdr_fname, preload=True)

    # The event with two channels is written twice (once per channel). Versions of MNE
    # with https://github.com/mne-tools/mne-python/pull/14800 read it as one event with
    # both channels. Older versions read two events and ignore all channels.
    if any(raw.annotations.ch_names):
        n_repeats = 1
        event_ch_names = [("ch_1",), (), (), ("ch_1", "ch_2")]
    else:
        n_repeats = 2
        event_ch_names = [()] * 5
    assert len(raw.annotations) == len(events) - 1 + n_repeats
    assert list(raw.annotations.ch_names) == event_ch_names

    # note: MNE orders events by onset, use sorted
    onsets = np.array([ev["onset"] / raw.info["sfreq"] for ev in events])
    onsets = sorted(onsets)[:-1] + [1.0] * n_repeats
    np.testing.assert_array_equal(raw.annotations.onset, onsets)

    # test duration and description as well
    durations = [i / raw.info["sfreq"] for i in [1, 10, 1] + [1] * n_repeats]
    np.testing.assert_array_equal(raw.annotations.duration, durations)

    descr = [
        "Comment/Some string :-)",
        "Stimulus/S   1",
        "Stimulus/S1234",
    ] + ["Response/R   2"] * n_repeats
    np.testing.assert_array_equal(raw.annotations.description, descr)

    # smoke test forming events from annotations
    _events, _event_id = mne.events_from_annotations(raw)
    for _d in descr:
        assert _d in _event_id


# Neo ignores the resolution of float files, so only 1 can be read back correctly:
# https://github.com/NeuralEnsemble/python-neo/issues/2003
@pytest.mark.parametrize(
    "fmt, resolution, atol",
    [("binary_float32", 1, 1e-11), ("binary_int16", 0.1, 5.1e-8)],
)
def test_read_with_neo(tmp_path, fmt, resolution, atol):
    """Test that a reader that is independent of MNE-Python gets the same recording."""
    write_brainvision(
        data=data,
        sfreq=sfreq,
        ch_names=ch_names,
        fname_base=fname,
        folder_out=tmp_path,
        events=events_array,
        resolution=resolution,
        fmt=fmt,
    )
    segment = neo.io.BrainVisionIO(tmp_path / f"{fname}.vhdr").read_segment()

    (signal,) = segment.analogsignals
    assert_array_equal(signal.array_annotations["channel_names"], ch_names)
    assert signal.sampling_rate.rescale("Hz").item() == sfreq
    assert_allclose(signal.rescale("V").magnitude.T, data, rtol=0, atol=atol)

    (markers,) = segment.events
    assert_array_equal(markers.labels, ["S  1", "S  1", "S  2", "S  2"])
    # Released versions of Neo place all markers one sample late.
    assert_allclose(np.diff(markers.times.rescale("s").magnitude), 1)


def test_coordinates_in_header(tmp_path):
    """Test electrode positions against values derived by hand."""
    positions = {
        "left ear": (-0.08, 0, 0),
        "right ear": (0.08, 0, 0),
        "nasion": (0, 0.095, 0),
        "back": (0, -0.095, 0),
        "vertex": (0, 0, 0.1),
        "left front": (-0.05, 0.05, 0),
        "below": (0.03, 0, -0.03),
    }
    landmarks = {"LPA": (-0.07, 0, 0), "RPA": (0.07, 0, 0), "Nasion": (0, 0.09, 0)}
    write_brainvision(
        data=np.zeros((8, 10)),
        sfreq=sfreq,
        ch_names=["unknown", *positions],
        fname_base=fname,
        folder_out=tmp_path,
        coordinates=positions | landmarks,
    )
    header = (tmp_path / f"{fname}.vhdr").read_text(encoding="utf-8")
    section = header.split("[Coordinates]\n")[1].split("\n\n[Comment]")[0]
    lines = section.splitlines()
    assert lines[:9] == [
        "; Each entry: Ch<Channel number>=<Radius>,<Theta>,<Phi>",
        "; Radius defined in millimeters (mm).",
        "; Radius of 0 signifies invalid position for a given electrode.",
        "; If all coordinates are on an (idealized) spherical head model, Radius will "
        "be 1 for all entries.",
        '; The coordinate system is "Captrak", see definition of axes below.',
        "; The X-axis goes from the left preauricular point towards (through) the "
        "right preauricular point.",
        "; The Y-axis goes orthogonally to the X-axis and towards (through) the "
        "nasion.",
        "; The Z-axis goes orthogonally to the X-Y-plane upwards.",
        "; Below are the coordinates for left and right preauricular points, and the "
        "nasion.",
    ]
    assert lines[9:] == [
        "; LPA=70,-90,0",
        "; RPA=70,90,0",
        "; Nasion=90,90,90",
        "Ch1=0,0,0",
        "Ch2=80,-90,0",
        "Ch3=80,90,0",
        "Ch4=95,90,90",
        "Ch5=95,90,-90",
        "Ch6=100,0,0",
        "Ch7=70.7107,-90,-45",
        "Ch8=42.4264,135,0",
    ]


@pytest.mark.parametrize("dtype", [float, np.float16])
@pytest.mark.parametrize("radius", [0.095, 1])
def test_coordinates_roundtrip(tmp_path, radius, dtype):
    """Test that MNE-Python reads back the electrode positions."""
    directions = np.random.default_rng(0).normal(size=(n_chans, 3))
    directions /= np.linalg.norm(directions, axis=1, keepdims=True)
    positions = (radius * directions).astype(dtype)
    write_brainvision(
        data=data,
        sfreq=sfreq,
        ch_names=ch_names,
        fname_base=fname,
        folder_out=tmp_path,
        coordinates=dict(zip(ch_names, positions)),
    )
    raw = mne.io.read_raw_brainvision(tmp_path / f"{fname}.vhdr")
    assert "LPA" not in (tmp_path / f"{fname}.vhdr").read_text(encoding="utf-8")
    ch_pos = raw.get_montage().get_positions()["ch_pos"]
    # MNE-Python scales idealized positions to a head radius of 0.095 m.
    expected = positions.astype(float)
    if radius == 1:
        expected *= 0.095 / np.linalg.norm(expected, axis=1, keepdims=True)
    assert_allclose([ch_pos[ch] for ch in ch_names], expected, rtol=0, atol=1e-6)


@pytest.mark.parametrize(
    "coordinates, match",
    [
        ([(0, 0, 0.1)], "must be a dict"),
        ({"Cz": (0, 0, 0.1)}, "not in the data: \\['Cz'\\]"),
        ({"ch_0": (0, 0.1)}, r"must be \(x, y, z\)"),
        ({"ch_0": (0, 0, np.nan)}, "must be finite"),
        ({"ch_0": (0, 0, 0)}, "not at the origin"),
        ({"ch_0": (0, 0, 95)}, "in meters"),
        ({"ch_0": (0, 0, 0.95)}, "in meters"),
        ({"ch_0": (0, 0, 1), "ch_1": (0, 0, 0.1)}, "all or none"),
    ],
)
def test_invalid_coordinates(tmp_path, coordinates, match):
    """Test that unusable electrode positions are rejected before writing files."""
    with pytest.raises(ValueError, match=match):
        write_brainvision(
            data=data,
            sfreq=sfreq,
            ch_names=ch_names,
            fname_base=fname,
            folder_out=tmp_path,
            coordinates=coordinates,
        )
    assert not list(tmp_path.iterdir())
