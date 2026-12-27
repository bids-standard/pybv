"""Write the recordings that read_recording.m checks."""

# Authors: pybv developers
# SPDX-License-Identifier: BSD-3-Clause

import numpy as np

from pybv import write_brainvision

if __name__ == "__main__":
    data_uv = 100 * np.arange(1, 4)[:, np.newaxis] + np.arange(1000)
    for fmt in ("binary_float32", "binary_int16"):
        write_brainvision(
            data=data_uv * 1e-6,
            sfreq=250,
            ch_names=["Cz", "T7", "Fp1"],
            fname_base=fmt,
            folder_out=".",
            events=np.array([[10, 1], [500, 23]]),
            fmt=fmt,
        )
