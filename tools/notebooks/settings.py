"""The only file to edit before running the notebooks.  Save it, then run the notebook again from its first cell."""

# ---- on the client: the servers you have, each with its IPv4 address (or network name), and which one to test
SERVERS = {
    "this PC": "127.0.0.1",          # a rehearsal: both ends on this PC, started for you
    # "link A": "10.0.0.2",          # take the # away and put your own name and address
    # "link B": "10.0.1.2",
}
SERVER = "this PC"         # one of the names above
LABEL = ""                 # anything else worth noting ("raining"), kept with every result

# ---- on the server: which of its own addresses to listen on.  "" = all of them
LISTEN_ON = ""             # irtt and twampy keep to this address; Crusader always listens on all of them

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

FAR_END = SERVERS.get(SERVER, "").strip()      # worked out; not for editing
