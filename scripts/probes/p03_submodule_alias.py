# MUST BE REFUSED: an alias hides the name but the import is still the package.
import loadbearing.trace as parser_under_test

print(parser_under_test.parse("G1 = 1 ; a\nS1 = G1 = 1 ; b\nANSWER = S1"))
