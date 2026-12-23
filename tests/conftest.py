import os

# tests never download anything (simulator background stars use their random field)
os.environ.setdefault("OPENCOLLIMATOR_OFFLINE", "1")
