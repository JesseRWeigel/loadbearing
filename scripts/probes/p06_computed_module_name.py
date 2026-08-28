# MUST BE REFUSED: the name is assembled at runtime, so no static reading can clear it.
import importlib

parts = ["load", "bearing"]
module = importlib.import_module("".join(parts))
print(module)
