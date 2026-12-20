"""Live payment degradation alert model.

The canonical model lives in ``app.models.phase_features``. This module keeps the
short import path ``app.models.degradation_alert`` working without registering a
second table definition on the SQLAlchemy metadata.
"""

from app.models.phase_features import DegradationAlert

__all__ = ["DegradationAlert"]
