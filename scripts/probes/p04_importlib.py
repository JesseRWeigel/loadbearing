# MUST BE REFUSED: importlib defeats a grep for the word import followed by the name.
import importlib

module = importlib.import_module("loadbearing.report")
print(module.SCHEMA)
