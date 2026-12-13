"""Vulture whitelist: kernel public API used by upcoming slices."""

from walkcroc.kernel.scheduler import prioritise, reorganise
from walkcroc.slices.browser_walk.pool import BrowserCM

_ = (BrowserCM, prioritise, reorganise)
