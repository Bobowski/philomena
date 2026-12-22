"""The relay's config: coturn 4.18 reads a denied range that starts at `::` as "from any address"."""

import hashlib
from pathlib import Path

CONF = Path(__file__).resolve().parents[1] / "coturn" / "turnserver.conf"


def test_no_denied_range_starts_at_the_ipv6_zero_address():
    ranges = [
        line.partition("=")[2]
        for line in CONF.read_text().splitlines()
        if line.startswith("denied-peer-ip=")
    ]
    assert "10.0.0.0-10.255.255.255" in ranges and "169.254.0.0-169.254.255.255" in ranges
    assert not [r for r in ranges if r.partition("-")[0] == "::"]


def test_the_compose_label_names_this_config():
    """A stale label would leave the relay on the old config after a deploy."""
    digest = hashlib.sha256(CONF.read_bytes()).hexdigest()[:12]
    assert f'turnserver.conf: "{digest}"' in (CONF.parents[1] / "compose.yml").read_text()
