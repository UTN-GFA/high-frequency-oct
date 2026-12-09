"""Tests of ProcessingDraft (Model) and ProcessingEditor (ViewModel)."""

from dataclasses import replace

import pytest

from hfoct.live_view import LiveViewConfigError, ProcessingDraft, ProcessingEditor
from hfoct.live_view.editor import EXTERNAL_CHANGE_MESSAGE
from hfoct.processing import (
    BackgroundReference,
    ProcessingConfigError,
    ProcessingSession,
)
from hfoct.spectrometer import DEFAULT_SETTINGS, SpectrometerSession
from tests.live_view.conftest import make_frame


def test_draft_validates_discretization() -> None:
    """Unknown discretization raises LiveViewConfigError(field='discretization')."""
    with pytest.raises(LiveViewConfigError) as error:
        ProcessingDraft(discretization="hz")
    assert error.value.field == "discretization"


def test_draft_step_mode_requires_band_and_step(processing: ProcessingSession) -> None:
    """Step mode fills band/step from resolved and checks missing fields."""
    resolved = processing.resolved
    assert resolved is not None
    draft = ProcessingDraft.from_config(
        processing.config, discretization="step", resolved=resolved
    )
    assert draft.min_opd_nm == resolved.min_opd_nm
    assert draft.max_opd_nm == resolved.max_opd_nm
    assert draft.opd_step_nm == resolved.opd_step_nm

    cfg = draft.to_config("none")
    assert cfg.min_opd_nm == resolved.min_opd_nm

    with pytest.raises(LiveViewConfigError) as err_min:
        replace(draft, min_opd_nm=None).to_config("none")
    assert err_min.value.field == "min_opd_nm"

    with pytest.raises(LiveViewConfigError) as err_max:
        replace(draft, max_opd_nm=None).to_config("none")
    assert err_max.value.field == "max_opd_nm"

    with pytest.raises(LiveViewConfigError) as err_step:
        replace(draft, opd_step_nm=None).to_config("none")
    assert err_step.value.field == "opd_step_nm"


def test_editor_edit_apply_revert_and_reset(processing: ProcessingSession) -> None:
    """edit/apply/revert/reset_band update draft, preview, issue and session."""
    editor = ProcessingEditor(processing)
    assert not editor.dirty
    assert editor.preview is not None
    assert editor.issue is None

    # Valid edit
    editor.edit(
        replace(editor.draft, min_opd_nm=100_000.0, max_opd_nm=500_000.0)
    )
    assert editor.dirty
    assert editor.preview is not None
    assert editor.issue is None

    editor.revert()
    assert not editor.dirty
    assert editor.draft.min_opd_nm is None

    # Invalid edit keeps issue and fails apply() without changing session.
    editor.edit(
        replace(editor.draft, min_opd_nm=600_000.0, max_opd_nm=100_000.0)
    )
    assert editor.preview is None
    assert editor.issue is not None
    assert editor.dirty
    before = processing.config
    editor.apply()
    assert processing.config == before
    assert editor.issue is not None

    # Apply valid band then reset_band().
    editor.edit(
        replace(editor.draft, min_opd_nm=100_000.0, max_opd_nm=500_000.0)
    )
    editor.apply()
    assert not editor.dirty
    assert processing.config.min_opd_nm == 100_000.0

    editor.reset_band()
    assert processing.config.min_opd_nm is None
    assert processing.config.max_opd_nm is None
    assert editor.draft.min_opd_nm is None


def test_editor_background_mode_and_external_changes(
    spectrometer: SpectrometerSession, processing: ProcessingSession
) -> None:
    """Background mode changes immediately; external config changes respect dirty."""
    editor = ProcessingEditor(processing)

    # C9: reference without background sets issue and leaves mode unchanged.
    editor.set_background_mode("reference")
    assert editor.issue is not None
    assert processing.config.background_mode == "none"

    # Provide a background and enable reference.
    ref = BackgroundReference.from_lines(
        make_frame().lines, settings=DEFAULT_SETTINGS, camera_id="sim"
    )
    processing.set_background(ref)
    assert editor.background_available
    editor.set_background_mode("reference")
    assert processing.config.background_mode == "reference"

    # Mode-only external change does not disturb clean or dirty draft.
    editor.edit(replace(editor.draft, length_opd=256))
    processing.set_config(replace(processing.config, background_mode="frame_mean"))
    assert editor.message == ""
    assert editor.draft.length_opd == 256

    # Clean draft follows external config silently.
    editor.revert()
    processing.set_config(replace(processing.config, length_opd=300))
    assert editor.draft.length_opd == 300
    assert editor.message == ""

    # Dirty draft is kept with EXTERNAL_CHANGE_MESSAGE.
    editor.edit(replace(editor.draft, length_opd=400))
    processing.set_config(replace(processing.config, length_opd=512))
    assert editor.draft.length_opd == 400
    assert editor.message == EXTERNAL_CHANGE_MESSAGE

    # Disconnecting clears processor -> preview becomes None without error.
    spectrometer.disconnect_camera()
    processing.set_wavelength_axis(None)
    assert editor.preview is None
    with pytest.raises(ProcessingConfigError):
        ProcessingDraft(dc_rejection_factor=-1.0).to_config("none")
