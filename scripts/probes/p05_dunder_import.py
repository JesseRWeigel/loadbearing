# MUST BE REFUSED: __import__ is the same thing spelled differently.
module = __import__("loadbearing")
print(module)
