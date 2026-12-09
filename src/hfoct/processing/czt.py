"""Precomputed chirp-z transform (Bluestein) in ``complex64`` (A2, A8).

Evaluates, for each row ``y`` of real samples,

    X_m = Σ_j y_j · exp(−i·(start + m·step)·j),   m = 0 … n_out − 1,

which is the DTFT of the row on an arbitrary band. With ``start = min_opd·δk``
and ``step = opd_step·δk`` it is exactly what
``scipy.signal.ZoomFFT(n_k, [min/2π, max/2π], length_opd, fs=1/δk,
endpoint=False)`` computes in float64; the tests use that as the reference.

Bluestein's identity ``m·j = (m² + j² − (m − j)²)/2`` gives

    X_m = post_m · Σ_j (y_j·pre_j) · h_{m−j},

with ``pre_j = exp(−i·(start·j + step·j²/2))``, ``post_m = exp(−i·step·m²/2)``
and ``h_n = exp(i·step·n²/2)``: a circular convolution of length
``L ≥ n_in + n_out − 1``, done with two FFTs. The chirps and the FFT of the
filter are computed once, in float64, and stored in ``complex64``. The output
scale and the ``1/L`` of the inverse FFT are folded into the filter, and
``|post_m| = 1``, so the magnitude skips ``post``.
"""

import numpy as np
import scipy.fft

# Rows transformed together, bounded so that one complex64 work buffer holds
# at most 2**22 elements (32 MiB). The result does not depend on it: every row
# is transformed independently.
_BATCH_ELEMENTS = 2**22
# One thread per FFT: with 100 lines, scipy's workers=-1 was not faster on the
# benchmark laptop, and the caller's thread is the unit of parallelism.
_WORKERS = 1


def _unit(phase: np.ndarray) -> np.ndarray:
    """Return ``exp(i·phase)`` in complex128, faster than the complex ``exp``."""
    out = np.empty(phase.shape, dtype=np.complex128)
    np.cos(phase, out=out.real)
    np.sin(phase, out=out.imag)
    return out


class ChirpZ:
    """Band-limited DTFT of real rows, precomputed for fixed sizes and band.

    Immutable after construction and reentrant: :meth:`magnitude` and
    :meth:`transform` only read the precomputed arrays, so several threads may
    call them at once.

    Attributes:
        n_in: Samples per input row.
        n_out: Frequencies per output row.
        fft_length: Length ``L`` of the circular convolution.

    """

    def __init__(
        self,
        n_in: int,
        n_out: int,
        start_rad: float,
        step_rad: float,
        *,
        scale: float = 1.0,
    ) -> None:
        """Precompute the chirps and the FFT of the filter.

        Args:
            n_in: Samples per input row, at least 1.
            n_out: Frequencies per output row, at least 1.
            start_rad: Angular frequency of the first output, in rad/sample.
            step_rad: Angular step between outputs, in rad/sample.
            scale: Factor applied to the output (``1/n_k`` in the processor).

        """
        self.n_in = n_in
        self.n_out = n_out
        length = scipy.fft.next_fast_len(n_in + n_out - 1)
        self.fft_length = length

        j = np.arange(n_in, dtype=np.float64)
        m = np.arange(n_out, dtype=np.float64)
        # Exact squares up to 2**53; phases in float64.
        pre = _unit(-(start_rad * j + (step_rad / 2.0) * j**2))
        chirp_out = _unit((step_rad / 2.0) * m**2)
        post = np.conj(chirp_out)
        # h_n for n = −(n_in − 1) … n_out − 1, laid out circularly: h[n] for
        # n ≥ 0 and h[L − n] for the negative ones (h is even in n).
        filt = np.zeros(length, dtype=np.complex128)
        filt[:n_out] = chirp_out
        if n_in > 1:
            chirp_in = _unit((step_rad / 2.0) * j[1:] ** 2)
            filt[length - (n_in - 1) :] = chirp_in[::-1]
        # The inverse FFT runs with norm="forward" (no 1/L), so 1/L goes here.
        filter_fft = scipy.fft.fft(filt) * (scale / length)

        self._pre = pre.astype(np.complex64)
        self._post = post.astype(np.complex64)
        self._filter_fft = filter_fft.astype(np.complex64)
        for array in (self._pre, self._post, self._filter_fft):
            array.flags.writeable = False
        self._batch_rows = max(1, _BATCH_ELEMENTS // length)

    def transform(self, rows: np.ndarray) -> np.ndarray:
        """Return the complex transform of each row.

        Args:
            rows: Real samples ``(n_rows, n_in)``.

        Returns:
            ``(n_rows, n_out)`` ``complex64``, already multiplied by ``scale``.

        """
        out = np.empty((rows.shape[0], self.n_out), dtype=np.complex64)
        for start in range(0, rows.shape[0], self._batch_rows):
            stop = start + self._batch_rows
            np.multiply(
                self._convolve(rows[start:stop]), self._post, out=out[start:stop]
            )
        return out

    def magnitude(self, rows: np.ndarray, out: np.ndarray) -> None:
        """Write ``|X|·scale`` of each row into ``out``.

        Args:
            rows: Real samples ``(n_rows, n_in)``.
            out: Destination ``(n_rows, n_out)``, usually ``float64``.

        """
        for start in range(0, rows.shape[0], self._batch_rows):
            stop = start + self._batch_rows
            np.abs(self._convolve(rows[start:stop]), out=out[start:stop])

    def _convolve(self, rows: np.ndarray) -> np.ndarray:
        """Return ``X_m / post_m`` (scaled) for a batch of rows."""
        work = np.zeros((rows.shape[0], self.fft_length), dtype=np.complex64)
        # Rows with NaN or inf stay non-finite; the caller marks them (E3).
        with np.errstate(invalid="ignore", over="ignore"):
            np.multiply(rows, self._pre, out=work[:, : self.n_in], casting="same_kind")
            spectrum = scipy.fft.fft(work, axis=-1, overwrite_x=True, workers=_WORKERS)
            spectrum *= self._filter_fft
            conv = scipy.fft.ifft(
                spectrum, axis=-1, overwrite_x=True, norm="forward", workers=_WORKERS
            )
        return conv[:, : self.n_out]
