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

# ---- a one-way link: oneway_sender.ipynb and oneway_receiver.ipynb (nothing comes back)
ONEWAY_TOOL = "mgen"       # "mgen" (US Naval Research Laboratory's MGEN), or "oneway" (real voice format).  The same on both machines
# only the sender reads these four
ONEWAY_TO = "127.0.0.1"    # the receiver's address; or a multicast address such as "239.255.77.7" (see oneway_sender)
ONEWAY_SECONDS = 60        # length of each part
ONEWAY_LOAD_MBIT = 0       # above 0: a second part with this many Mbit/s beside the streams, to fill the link
ONEWAY_FROM = ""           # this machine's address to send from; "" = Windows chooses.  With "mgen", multicast only
# the receiver reads these
ONEWAY_LISTEN_ON = ""      # this machine's address to listen on; "" = all
ONEWAY_GROUP = ""          # the multicast address, if the sender uses one
ONEWAY_WAIT = 600          # how long to wait for the sender, in seconds
ONEWAY_DELAY_MS = 0        # the link's own delay, if known, for the call score; a one-way test cannot measure it

# ---- recording without stopping: start-recorder.cmd (and autostart-on.cmd to start it whenever you log in)
RECORD = ["each way", "call"]   # on the client: "each way", "call", "oneway send".  On the far machine: "server", "oneway receive"
RECORD_FOLDER = ""         # "" = results\recordings in this folder
RECORD_PIECE_MINUTES = 2   # irtt saves a file at the end of each piece; a crash or power cut loses this much at most
RECORD_FILE_MINUTES = 60   # MGEN writes as it goes, into a new file this often
RECORD_MAX_GB = 0          # 0 = keep everything.  Otherwise the oldest days are deleted beyond this (about 0.4 GB a day here)
RECORD_MIN_FREE_GB = 2     # it stops, saying so, rather than fill the disk

TRIPPY_ROUNDS = 240        # about 4 a second
TRIPPY_TCP_PORT = 80       # a port that is open on the far machine

USE_TWAMPY = True          # False if the far machine has no Python: 01 then runs irtt only

# Ports the far-end programs listen on (these are what the far-end-*.cmd files use)
IRTT_PORT, TWAMPY_PORT, CRUSADER_PORT = 2112, 20001, 35481

FAR_END = SERVERS.get(SERVER, "").strip()      # worked out; not for editing
