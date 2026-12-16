"""Testlerin agent_system modüllerini doğrudan içe aktarabilmesi için sys.path ayarı."""

import sys
from pathlib import Path

AGENT_ROOT = Path(__file__).resolve().parent.parent
if str(AGENT_ROOT) not in sys.path:
    sys.path.insert(0, str(AGENT_ROOT))


def pytest_configure(config) -> None:  # type: ignore[no-untyped-def]
    config.addinivalue_line(
        "markers",
        "live: gerçek LM Studio sunucusu gerektiren canlı entegrasyon testleri",
    )
