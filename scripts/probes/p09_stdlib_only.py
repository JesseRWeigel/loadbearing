# MUST BE ACCEPTED: stdlib only, nothing from the package under test.
import json
import re
from fractions import Fraction

print(Fraction(json.loads('"3/4"').replace("/", "/")), re.escape("ok"))
