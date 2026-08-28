# MUST BE REFUSED: a relative import resolves against whatever package contains the file.
from . import trace

print(trace)
