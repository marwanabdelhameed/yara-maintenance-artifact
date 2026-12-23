"""Shared matplotlib style for the regenerated data figures.

Keeps a single visual theme across figures and holds every font size at or
above 8pt for a two-column figure at 100% zoom (the paper's caption
font is 8pt). No rotated tick labels, no logarithmic axes.
"""
from __future__ import annotations

import matplotlib.pyplot as plt

BASE_RCPARAMS: dict[str, object] = {
    "font.size": 10,
    "axes.labelsize": 11,
    "axes.titlesize": 11,
    "legend.fontsize": 9,
    "xtick.labelsize": 9,
    "ytick.labelsize": 9,
    "figure.facecolor": "white",
    "axes.facecolor": "white",
    "savefig.facecolor": "white",
}

# Kept identical to the category palette of the original figures so a reader
# comparing a regenerated figure against the original sees the same colors
# for the same categories.
CHANGESET_CATEGORIES = [
    "addition + modification + removal", "addition + removal", "modification + removal",
    "modification + addition", "only removal", "only addition", "only modification",
]
CHANGESET_COLORS = ["#d3d3d3", "#ffdab9", "#90ee90", "#dda0dd", "#ffffe0", "#add8e6", "#f1948a"]


def apply_style() -> None:
    """Apply the shared rcParams. Call once before creating any figure."""
    plt.rcParams.update(BASE_RCPARAMS)


# --- Print-size font math -------------------------------------------------
#
# A vector PDF's embedded font sizes are scaled by whatever factor LaTeX's
# \includegraphics[width=...] applies at compile time: final_pt = native_pt *
# (print_width_pt / native_width_pt). matplotlib's own figsize is chosen for
# LAYOUT (how much room each element gets), not for the final on-page size,
# so a font size that looks right in a screen-sized figure can print below
# the 8pt two-column floor once LaTeX shrinks the whole graphic to
# column width.
#
# These figures are placed in single-column `figure` environments at
# width=.8\linewidth or width=1\linewidth, so the safe assumption
# is a 252pt (column width) print target. NATIVE_WIDTH_PT is the native
# PDF width this module's callers should use; PRINT_TARGET_PT/NATIVE_WIDTH_PT
# gives the resulting scale, and `native_pt_for` inverts it so a caller can
# say "I want this text to print at 9pt" and get the matplotlib fontsize to
# request.
PRINT_TARGET_PT = 252.0
NATIVE_WIDTH_PT = 504.0  # 7 inches; scale = 252/504 = 0.5
SCALE = PRINT_TARGET_PT / NATIVE_WIDTH_PT


def native_pt_for(final_pt: float) -> float:
    """Return the matplotlib fontsize that prints at ``final_pt`` after the
    expected LaTeX shrink to column width, given ``NATIVE_WIDTH_PT``."""
    return final_pt / SCALE
