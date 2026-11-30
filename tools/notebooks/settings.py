"""The only file to edit before running the notebooks.  Save it, then run the notebook again from its first cell."""

FAR_END = "127.0.0.1"      # the far machine's address.  127.0.0.1 = rehearsal: both ends on this PC, started for you
LABEL = "rehearsal"        # a name for this set-up ("bench, link A", "raining"), kept with every result

SECONDS = 60               # length of the each-way test
TWAMPY_PROBES = 300        # probes for the cross-check (10 a second, at most 9999)
CALL_SECONDS = 60          # length of the phone-call test
LOAD_SECONDS = 10          # how long each busy-link test fills the link
BUSY_CALL_SECONDS = 20     # length of the call while the link is full

TRIPPY_ROUNDS = 240        # about 4 a second
TRIPPY_TCP_PORT = 80       # a port that is open on the far machine

USE_TWAMPY = True          # False if the far machine has no Python: 01 then runs irtt only

# Ports the far-end programs listen on (these are what the far-end-*.cmd files use)
IRTT_PORT, TWAMPY_PORT, CRUSADER_PORT = 2112, 20001, 35481
