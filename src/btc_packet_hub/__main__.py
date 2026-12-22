"""Allow `python -m btc_packet_hub` execution."""

import sys

from btc_packet_hub.cli import main

if __name__ == "__main__":
    sys.exit(main())
